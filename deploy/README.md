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
| `railway/setup.sh` | Cấu hình Railway một lần bằng CLI: Postgres, service `api` và `web`, region Singapore, 1 replica, Dockerfile, pre-deploy migration, healthcheck, restart policy, biến (bí mật đi qua stdin) và domain cho `web`. Chạy lại an toàn, không tự deploy. |
| `railway/redeploy.sh` | Mỗi khi `main` có code mới: chạy `check-contract.sh`, đẩy `api` và `web` lên, chờ tới khi xong, kiểm `/`, `/healthz`, `/api/health` và tunnel. `--loadtest` để chạy thêm load test 5 người. |
| `laptop/voice-tunnel.sh` | Chạy worker, làm nóng TTS và STT, mở Quick Tunnel, tự kiểm qua tunnel (401 khi thiếu token, đo stream). Tùy chọn `--update-railway` để tự đặt `FINTWIN_VOICE_WORKER_URL`. |
| `loadtest/concurrent_users.py` | Giả lập N người đồng thời: phiên, chat, LLM, STT, TTS. Kiểm số liệu của hồ sơ `standard`. |
| `check-contract.sh` | Kiểm code ứng dụng còn khớp với các giả định của thư mục này. Chạy lại sau mỗi lần merge code của người khác. |

## Dùng

```bash
railway login                                            # một lần
VOICE_PYTHON=<python của venv worker> deploy/laptop/voice-tunnel.sh   # laptop: worker + tunnel, giữ terminal mở
deploy/railway/setup.sh --new fintwin-demo               # một lần (hoặc `railway link` rồi chạy không có --new)
deploy/railway/redeploy.sh                               # lần đầu và sau mỗi lần merge vào main
```

- Tunnel chạy lại thì URL đổi: chạy `deploy/laptop/voice-tunnel.sh --update-railway`, API tự redeploy.
- Các lệnh trên cần thư mục đã link với project Railway (`railway link`); link gắn theo đường dẫn thư mục.
- `setup.sh` không Seal được biến qua CLI. Nếu muốn, Seal `FINTWIN_DEEPSEEK_API_KEY` và `FINTWIN_VOICE_WORKER_TOKEN` trên dashboard.
- API **không** có domain public; chỉ `web` gọi tới nó qua mạng riêng.

## Đã đo (02/12/2026, laptop RTX 3050 4 GB, qua đúng image nginx này)

- **Chat 10 người đồng thời:** 40/40 lượt 200 và đúng số, p50 0,71 s. Lượt nào qua DeepSeek thì có thể mất 1–6 s tùy lúc.
- **VieNeu trên GPU chỉ đọc mượt 1 câu một lúc.** Câu thứ hai chờ tối đa 10 s, câu thứ ba nhận 429 và web đọc bằng giọng của trình duyệt.
  - Chạy 2 worker trên cùng GPU **không** tăng thông lượng (2 câu: 10,1 s so với 10,65 s khi xếp hàng) và làm mỗi luồng chậm hơn thời gian phát. Vì vậy giữ 1 worker.
- **Quick Tunnel** (edge `sin15`) chỉ thêm khoảng 0,15–0,3 s ở byte đầu và vẫn stream; không bị gom như SSE.
- **STT** nạp model mất khoảng 3 s ở lần đầu. Script đã làm nóng sẵn; khi đã nóng, mỗi câu mất khoảng 0,3 s.
- **Railway thật** (03/12/2026, Singapore, `main` @ 148724f): 5 người có giọng nói, agent 20/20 đúng số, p50 0,9–1,2 s; câu đọc trùng lúc nhận 429 và chuyển sang giọng trình duyệt.

## Giới hạn đã biết

- Tunnel đổi URL khi cloudflared chạy lại, nên API phải redeploy (khoảng 1–2 phút). Phiên lưu trong Postgres vẫn còn, nhưng mất ngữ cảnh hội thoại đang giữ trong bộ nhớ.
- API giữ một số trạng thái trong bộ nhớ (replay, frame mua sắm, lượt đọc). Chỉ chạy **1 replica và 1 tiến trình uvicorn**.
- Môi trường Railway phải là dual-stack, tức project tạo sau 16/10/2025, vì API và nginx chỉ nghe IPv4.
- **Ổ Postgres chỉ 500 MB và không tăng được** (gói Hobby, đã thử dashboard và API ngày 03/12/2026).
  - Mỗi phiên demo sinh khoảng 1.500 dòng giao dịch (`services/api/fintwin/seed.py`), nên đừng chạy eval hay load test lớn lên bản thật.
  - `setup.sh` đã giới hạn WAL (`max_wal_size=96MB`), vì mặc định 1 GB là thứ làm đầy ổ.
  - Xem dung lượng: `railway volume list --json` (trường `currentSizeMB`).
- **Nếu ổ đầy**, Postgres báo "No space left on device" và crash liên tục; tạo phiên sẽ bị treo.
  - Xóa service Postgres cùng ổ của nó: `railway service delete --service Postgres --yes`, rồi `railway volume delete --volume <tên ổ> --yes`.
  - Chạy `deploy/railway/setup.sh` để tạo lại Postgres và nối lại biến, rồi `deploy/railway/redeploy.sh --skip-build --only api` để chạy migration. Mất khoảng 10 phút.
  - Chỉ mất các phiên demo cũ; dữ liệu demo được sinh lại cho mỗi phiên mới.
