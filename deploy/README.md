# deploy/: chạy bản demo cho vài người dùng qua Railway + Cloudflare Quick Tunnel

Thư mục này **chỉ thêm file mới**. Nó không sửa và không thay thế `Dockerfile.web`, `services/web/nginx.conf`, `compose.yaml` hay code ứng dụng; đường chạy Docker Compose giữ nguyên.

```text
Điện thoại ──HTTPS──► Railway "web" (nginx: SPA + Silero VAD) ──mạng riêng──► Railway "api" (Dockerfile.api) ──► Railway Postgres
                                                                                 │
                                                                                 └─HTTPS + bearer──► Quick Tunnel ──► laptop: voice worker
                                                                                                                       (Zipformer CPU + VieNeu GPU)
```

| File | Vai trò |
|---|---|
| `railway/Dockerfile.web` | Build SPA, bật 2 cờ voice, tải Silero VAD và kiểm SHA-256 lấy từ `services/web/src/voice/sileroVad.ts`, rồi chạy nginx. |
| `railway/nginx.conf.template` | Proxy `/api/*` sang API qua `API_UPSTREAM` (mặc định `api.railway.internal:8000`) và phân giải lại DNS mỗi 5 s. Không đệm luồng `/voice/speech`; nhận body tới 6 MB (ảnh hóa đơn ≤ 5 MB, audio); gzip; cache `/assets/`; có `/healthz`. |
| `railway/api.variables.example`, `railway/web.variables.example` | Biến dán vào Raw Editor của từng service. Chỉ có chỗ để điền, không chứa bí mật. |
| `laptop/voice-tunnel.sh` | Chạy worker, làm nóng TTS và STT, mở Quick Tunnel, tự kiểm qua tunnel (401 khi thiếu token, đo stream). Tùy chọn `--update-railway` để tự đặt `FINTWIN_VOICE_WORKER_URL`. |
| `loadtest/concurrent_users.py` | Giả lập N người đồng thời: phiên, chat, LLM, STT, TTS. Kiểm số liệu của hồ sơ `standard`. |
| `check-contract.sh` | Kiểm code ứng dụng còn khớp với các giả định của thư mục này. Chạy lại sau mỗi lần merge code của người khác. |

## Dùng

```bash
deploy/check-contract.sh --build                         # trước khi deploy
VOICE_PYTHON=<python của venv worker> deploy/laptop/voice-tunnel.sh --update-railway
railway up --service api --detach && railway up --service web --detach
python3 deploy/loadtest/concurrent_users.py --base https://<web>.up.railway.app/api --users 5
```

Phần cấu hình bấm tay trên Railway (một lần): tạo Postgres, 2 service `api` và `web`, region Singapore, dán biến, đặt pre-deploy `alembic -c alembic.ini upgrade head`, đặt healthcheck `/health` (api) và `/healthz` (web), và tạo domain cho `web`. API **không** có domain public.

## Đã đo (02/12/2026, laptop RTX 3050 4 GB, qua đúng image nginx này)

- **Chat 10 người đồng thời:** 40/40 lượt 200 và đúng số, p50 0,71 s. Lượt nào qua DeepSeek thì có thể mất 1–6 s tùy lúc.
- **VieNeu trên GPU chỉ đọc mượt 1 câu một lúc.** Câu thứ hai chờ tối đa 10 s, câu thứ ba nhận 429 và web đọc bằng giọng của trình duyệt.
  - Chạy 2 worker trên cùng GPU **không** tăng thông lượng (2 câu: 10,1 s so với 10,65 s khi xếp hàng) và làm mỗi luồng chậm hơn thời gian phát. Vì vậy giữ 1 worker.
- **Quick Tunnel** (edge `sin15`) chỉ thêm khoảng 0,15–0,3 s ở byte đầu và vẫn stream; không bị gom như SSE.
- **STT** nạp model mất khoảng 3 s ở lần đầu. Script đã làm nóng sẵn; khi đã nóng, mỗi câu mất khoảng 0,3 s.

## Giới hạn đã biết

- Tunnel đổi URL khi cloudflared chạy lại, nên API phải redeploy (khoảng 1–2 phút). Phiên lưu trong Postgres vẫn còn, nhưng mất ngữ cảnh hội thoại đang giữ trong bộ nhớ.
- API giữ một số trạng thái trong bộ nhớ (replay, frame mua sắm, lượt đọc). Chỉ chạy **1 replica và 1 tiến trình uvicorn**.
- Môi trường Railway phải là dual-stack, tức project tạo sau 16/10/2025, vì API và nginx chỉ nghe IPv4.
