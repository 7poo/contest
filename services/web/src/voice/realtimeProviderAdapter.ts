import { ApiError, api } from "../api";
import type { AgentTurnRequest, AgentTurnResponse, RealtimeSessionResponse } from "../api";
import {
  ProviderUnavailableError,
  type AdapterConnectContext,
  type AdapterStatus,
  type NormalizedVoiceEvent,
  type VoiceProviderAdapter,
  type VoiceTurnResult,
  type VoiceUserTurnInput,
} from "./providerAdapter";

const CHANNEL_OPEN_TIMEOUT_MS = 15_000;
const TRANSCRIPT_TIMEOUT_MS = 20_000;
const SESSION_DEADLINE_MS = 15 * 60_000;
const MAX_TRANSCRIPT_LENGTH = 2_000;
const MAX_EARLY_TRANSCRIPTS = 8;

interface RealtimeAdapterDependencies {
  getUserMedia(): Promise<MediaStream>;
  createPeerConnection(): RTCPeerConnection;
  createRealtimeSession(
    token: string,
    sdpOffer: string,
    signal?: AbortSignal,
  ): Promise<RealtimeSessionResponse>;
  postAgentTurn(token: string, request: AgentTurnRequest, signal?: AbortSignal): Promise<AgentTurnResponse>;
  closeRealtimeSession(token: string, sessionId: string): Promise<void>;
}

const browserDependencies: RealtimeAdapterDependencies = {
  getUserMedia: () => navigator.mediaDevices.getUserMedia({ audio: true, video: false }),
  createPeerConnection: () => new RTCPeerConnection(),
  createRealtimeSession: api.createRealtimeSession,
  postAgentTurn: api.postAgentTurn,
  closeRealtimeSession: api.closeRealtimeSession,
};

interface TranscriptWaiter {
  resolve: (transcript: string) => void;
  reject: (cause: Error) => void;
  timer: number;
  signal?: AbortSignal;
  abortListener?: () => void;
}

/**
 * One push-to-talk WebRTC transcription. The provider has no tools and never
 * creates an assistant response. A single manually committed audio buffer is
 * matched to its final transcription item before the text reaches /agent/turns.
 */
export class RealtimeProviderAdapter implements VoiceProviderAdapter {
  readonly kind = "realtime-provider" as const;
  private _status: AdapterStatus = "idle";
  private context: AdapterConnectContext | null = null;
  private peer: RTCPeerConnection | null = null;
  private channel: RTCDataChannel | null = null;
  private stream: MediaStream | null = null;
  private realtimeSessionId: string | null = null;
  private sessionDeadline: number | null = null;
  private rejectChannelOpen: ((cause: Error) => void) | null = null;
  private committedItemId: string | null = null;
  private earlyTranscripts = new Map<string, string>();
  private transcriptWaiter: TranscriptWaiter | null = null;
  private hasCommitted = false;
  private generation = 0;
  private listeners = new Set<(event: NormalizedVoiceEvent) => void>();
  private readonly dependencies: RealtimeAdapterDependencies;

  constructor(dependencies: RealtimeAdapterDependencies = browserDependencies) {
    this.dependencies = dependencies;
  }

  get status(): AdapterStatus {
    return this._status;
  }

  async connect(context: AdapterConnectContext): Promise<void> {
    if (this._status === "connected") return;
    const generation = ++this.generation;
    this._status = "connecting";
    this.context = context;

    try {
      this.assertActive(generation, context.signal);
      if (!globalThis.RTCPeerConnection || !navigator.mediaDevices?.getUserMedia) {
        throw new ProviderUnavailableError("mic_unavailable");
      }
      if (
        typeof window !== "undefined" &&
        !window.isSecureContext &&
        !["localhost", "127.0.0.1", "::1"].includes(window.location.hostname)
      ) {
        throw new ProviderUnavailableError("webrtc_connect_failed");
      }

      const stream = await this.dependencies.getUserMedia();
      if (!this.isActive(generation, context.signal)) {
        stream.getTracks().forEach((track) => track.stop());
        throw new DOMException("Aborted", "AbortError");
      }
      this.stream = stream;
      context.onMicrophoneStream?.(stream);
      for (const track of stream.getAudioTracks()) track.enabled = false;
      this.assertActive(generation, context.signal);

      const peer = this.dependencies.createPeerConnection();
      this.peer = peer;
      const channel = peer.createDataChannel("oai-events");
      this.channel = channel;
      channel.addEventListener("message", this.handleDataChannelMessage);
      channel.addEventListener("close", this.handleChannelClose);
      peer.addEventListener("connectionstatechange", this.handleConnectionStateChange);
      for (const track of stream.getAudioTracks()) peer.addTrack(track, stream);

      const offer = await peer.createOffer();
      this.assertActive(generation, context.signal);
      await peer.setLocalDescription(offer);
      this.assertActive(generation, context.signal);
      const sdpOffer = peer.localDescription?.sdp;
      if (!sdpOffer) throw new ProviderUnavailableError("webrtc_connect_failed");
      const response = await this.dependencies.createRealtimeSession(context.token, sdpOffer, context.signal);
      if (response.realtime_session_id) this.realtimeSessionId = response.realtime_session_id;
      if (!response.sdp_answer || !response.realtime_session_id) {
        throw new ProviderUnavailableError("webrtc_connect_failed");
      }
      this.assertActive(generation, context.signal);
      await peer.setRemoteDescription({ type: "answer", sdp: response.sdp_answer });
      this.assertActive(generation, context.signal);
      await this.waitForChannelOpen(context.signal, generation);

      this.assertActive(generation, context.signal);
      for (const track of stream.getAudioTracks()) track.enabled = true;
      this._status = "connected";
      this.sessionDeadline = window.setTimeout(() => {
        this.emit({ type: "turn.interrupted" });
        this.disconnect();
      }, SESSION_DEADLINE_MS);
    } catch (cause) {
      this.disconnect();
      if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
      if (cause instanceof ProviderUnavailableError) throw cause;
      if (cause instanceof ApiError && cause.status === 503) {
        throw new ProviderUnavailableError("no_provider_configured");
      }
      const errorName = cause && typeof cause === "object" && "name" in cause ? String(cause.name) : "";
      if (["NotAllowedError", "PermissionDeniedError", "SecurityError"].includes(errorName)) {
        throw new ProviderUnavailableError("mic_permission_denied");
      }
      throw new ProviderUnavailableError("webrtc_connect_failed");
    }
  }

  disconnect(): void {
    this.generation += 1;
    this.rejectChannelOpen?.(new ProviderUnavailableError("provider_disconnected"));
    this.rejectChannelOpen = null;
    if (this.sessionDeadline !== null) {
      window.clearTimeout(this.sessionDeadline);
      this.sessionDeadline = null;
    }
    const waiter = this.transcriptWaiter;
    if (waiter) this.rejectTranscript(waiter, new ProviderUnavailableError("provider_disconnected"));

    const channel = this.channel;
    if (channel?.readyState === "open" && !this.hasCommitted) {
      try {
        channel.send(JSON.stringify({ type: "input_audio_buffer.clear" }));
      } catch {
        // Local teardown continues even if the remote channel has already closed.
      }
    }
    channel?.removeEventListener("message", this.handleDataChannelMessage);
    channel?.removeEventListener("close", this.handleChannelClose);
    this.channel = null;
    try {
      channel?.close();
    } catch {
      // A closed channel is already clean.
    }

    const peer = this.peer;
    peer?.removeEventListener("connectionstatechange", this.handleConnectionStateChange);
    this.peer = null;
    try {
      peer?.close();
    } catch {
      // A closed peer is already clean.
    }

    this.stopMicrophone();
    this.earlyTranscripts.clear();
    this.committedItemId = null;
    this._status = "closed";

    const sessionId = this.realtimeSessionId;
    const token = this.context?.token;
    this.realtimeSessionId = null;
    this.context = null;
    if (sessionId && token) {
      void this.dependencies.closeRealtimeSession(token, sessionId).catch(() => {
        // The backend TTL remains the cleanup bound if the browser is offline.
      });
    }
    this.listeners.clear();
  }

  async sendUserTurn(input: VoiceUserTurnInput, signal?: AbortSignal): Promise<VoiceTurnResult> {
    const context = this.context;
    const channel = this.channel;
    if (!context || this._status !== "connected" || channel?.readyState !== "open") {
      throw new ProviderUnavailableError("provider_disconnected");
    }
    if (this.hasCommitted) throw new ProviderUnavailableError("provider_disconnected");
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");

    this.hasCommitted = true;
    this.stream?.getAudioTracks().forEach((track) => (track.enabled = false));

    const finalTranscript = this.waitForFinalTranscript(signal);
    try {
      channel.send(JSON.stringify({ type: "input_audio_buffer.commit" }));
    } catch {
      this.rejectCurrentTranscript(new ProviderUnavailableError("provider_disconnected"));
    }

    const transcript = await finalTranscript;
    const normalized = transcript.trim();
    if (!normalized) throw new ProviderUnavailableError("provider_disconnected");
    if (normalized.length > MAX_TRANSCRIPT_LENGTH) {
      throw new Error("Transcript exceeds the 2,000 character input limit.");
    }
    this.emit({ type: "transcript.final", text: normalized });

    return this.dependencies.postAgentTurn(
      context.token,
      {
        input_text: normalized,
        snapshot_id: context.snapshotId,
        ...(input.requestId ? { request_id: input.requestId } : {}),
        ...(context.workflowId && context.workflowRevision !== undefined
          ? { workflow_id: context.workflowId, workflow_revision: context.workflowRevision }
          : {}),
      },
      signal,
    );
  }

  subscribe(listener: (event: NormalizedVoiceEvent) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  private readonly handleDataChannelMessage = (message: MessageEvent<string>) => {
    let event: unknown;
    try {
      event = JSON.parse(message.data);
    } catch {
      return;
    }
    if (!event || typeof event !== "object") return;
    const candidate = event as { type?: unknown; item_id?: unknown; transcript?: unknown; content_index?: unknown };

    if (candidate.type === "error") {
      this.rejectCurrentTranscript(new ProviderUnavailableError("provider_disconnected"));
      if (this._status === "connecting") this.disconnect();
      return;
    }

    if (candidate.type === "input_audio_buffer.committed" && typeof candidate.item_id === "string") {
      if (!this.hasCommitted) return;
      this.committedItemId = candidate.item_id;
      this.stopMicrophone();
      const transcript = this.earlyTranscripts.get(candidate.item_id);
      if (transcript !== undefined) this.resolveTranscript(candidate.item_id, transcript);
      return;
    }

    if (
      candidate.type === "conversation.item.input_audio_transcription.completed" &&
      typeof candidate.item_id === "string" &&
      candidate.content_index === 0 &&
      typeof candidate.transcript === "string"
    ) {
      if (!this.hasCommitted || candidate.transcript.length > MAX_TRANSCRIPT_LENGTH) return;
      if (candidate.item_id === this.committedItemId) {
        this.resolveTranscript(candidate.item_id, candidate.transcript);
      } else {
        this.earlyTranscripts.set(candidate.item_id, candidate.transcript);
        while (this.earlyTranscripts.size > MAX_EARLY_TRANSCRIPTS) {
          const oldest = this.earlyTranscripts.keys().next().value;
          if (oldest === undefined) break;
          this.earlyTranscripts.delete(oldest);
        }
      }
    }
  };

  private readonly handleChannelClose = () => {
    if (this._status === "connected") this.emit({ type: "turn.interrupted" });
    this.disconnect();
  };

  private readonly handleConnectionStateChange = () => {
    if (this.peer?.connectionState === "failed" && this._status !== "closed") {
      if (this._status === "connected") this.emit({ type: "turn.interrupted" });
      this.disconnect();
    }
  };

  private waitForChannelOpen(signal: AbortSignal | undefined, generation: number): Promise<void> {
    const channel = this.channel;
    if (!channel || channel.readyState === "closed") {
      return Promise.reject(new ProviderUnavailableError("webrtc_connect_failed"));
    }
    if (channel.readyState === "open") return Promise.resolve();

    return new Promise((resolve, reject) => {
      const cleanup = () => {
        window.clearTimeout(timer);
        if (this.rejectChannelOpen === handleDisconnect) this.rejectChannelOpen = null;
        channel.removeEventListener("open", handleOpen);
        channel.removeEventListener("error", handleError);
        channel.removeEventListener("close", handleClose);
        this.peer?.removeEventListener("connectionstatechange", handlePeerState);
        signal?.removeEventListener("abort", handleAbort);
      };
      const finish = (cause?: Error) => {
        cleanup();
        if (cause) reject(cause);
        else resolve();
      };
      const handleOpen = () => finish();
      const handleError = () => finish(new ProviderUnavailableError("webrtc_connect_failed"));
      const handleClose = () => finish(new ProviderUnavailableError("webrtc_connect_failed"));
      const handleDisconnect = (cause: Error) => finish(cause);
      const handlePeerState = () => {
        if (this.peer?.connectionState === "failed" || this.peer?.connectionState === "closed") {
          finish(new ProviderUnavailableError("webrtc_connect_failed"));
        }
      };
      const handleAbort = () => finish(new DOMException("Aborted", "AbortError"));
      const timer = window.setTimeout(
        () => finish(new ProviderUnavailableError("webrtc_connect_failed")),
        CHANNEL_OPEN_TIMEOUT_MS,
      );
      channel.addEventListener("open", handleOpen, { once: true });
      channel.addEventListener("error", handleError, { once: true });
      channel.addEventListener("close", handleClose, { once: true });
      this.peer?.addEventListener("connectionstatechange", handlePeerState);
      this.rejectChannelOpen = handleDisconnect;
      signal?.addEventListener("abort", handleAbort, { once: true });
      if (signal?.aborted) handleAbort();
      else if (!this.isActive(generation, signal)) handleClose();
      else handlePeerState();
    });
  }

  private waitForFinalTranscript(signal?: AbortSignal): Promise<string> {
    return new Promise((resolve, reject) => {
      const timer = window.setTimeout(() => {
        this.rejectCurrentTranscript(new ProviderUnavailableError("provider_disconnected"));
      }, TRANSCRIPT_TIMEOUT_MS);
      const abortListener = () => this.rejectCurrentTranscript(new DOMException("Aborted", "AbortError"));
      this.transcriptWaiter = { resolve, reject, timer, signal, abortListener };
      signal?.addEventListener("abort", abortListener, { once: true });
      if (signal?.aborted) abortListener();
    });
  }

  private resolveTranscript(itemId: string, transcript: string): void {
    if (itemId !== this.committedItemId || !this.transcriptWaiter) return;
    const waiter = this.transcriptWaiter;
    this.transcriptWaiter = null;
    this.earlyTranscripts.delete(itemId);
    window.clearTimeout(waiter.timer);
    if (waiter.abortListener) waiter.signal?.removeEventListener("abort", waiter.abortListener);
    waiter.resolve(transcript);
  }

  private rejectCurrentTranscript(cause: Error): void {
    if (this.transcriptWaiter) this.rejectTranscript(this.transcriptWaiter, cause);
  }

  private rejectTranscript(waiter: TranscriptWaiter, cause: Error): void {
    if (this.transcriptWaiter === waiter) this.transcriptWaiter = null;
    window.clearTimeout(waiter.timer);
    if (waiter.abortListener) waiter.signal?.removeEventListener("abort", waiter.abortListener);
    waiter.reject(cause);
  }

  private emit(event: NormalizedVoiceEvent): void {
    for (const listener of this.listeners) listener(event);
  }

  private stopMicrophone(): void {
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = null;
    this.context?.onMicrophoneStream?.(null);
  }

  private isActive(generation: number, signal?: AbortSignal): boolean {
    return this.generation === generation && !signal?.aborted && this._status !== "closed";
  }

  private assertActive(generation: number, signal?: AbortSignal): void {
    if (!this.isActive(generation, signal)) throw new DOMException("Aborted", "AbortError");
  }
}
