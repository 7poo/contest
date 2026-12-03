# Cài đặt FinTwin Live: dependency, local, voice và Docker

Hướng dẫn cho code hiện tại, cập nhật 03/12/2026. Chạy lệnh từ thư mục gốc repo trừ khi có ghi khác. Lệnh Windows dùng **PowerShell 7**; khối `bash` dùng Linux/macOS hoặc Git Bash. Không cần cài mọi phần để thử chat.

Hãy bàn giao tài liệu cùng đúng commit hoặc bộ source chứa nó. Các thay đổi local chưa commit/push sẽ không có khi máy khác chỉ `git clone` remote; cần cập nhật đúng bản source trước khi chạy các script mới trong hướng dẫn.

## 1. Chọn cách chạy

| Cách chạy | Dịch vụ | Công cụ trên máy | Địa chỉ mặc định |
| --- | --- | --- | --- |
| Local text/ảnh | API + SQLite + Vite | Git, Python 3.12, uv, Node.js 24/npm | Web 5173, API 8000 |
| Local có giọng nói | Như trên + worker Zipformer/VieNeu | Thêm venv voice, model STT/VAD/TTS; GPU tùy chọn | Script: web 5174, API 8010, worker 8021 |
| Docker text/ảnh | PostgreSQL + migration + API + Nginx/web | Git, Docker Engine/Desktop + Compose | Web 8080, API 8000, DB 5433; đều bind loopback |
| Docker có giọng nói | Docker stack + worker chạy trên host | Docker và môi trường voice trên host | Browser → web → API container → host worker 8021 |

**GPU không bắt buộc cho API, chat, OCR hoặc STT.** OCR/LLM gọi dịch vụ bên ngoài. TTS có chế độ CPU; NVIDIA/CUDA là lựa chọn tăng tốc. Compose hiện chưa đóng gói voice worker thành container; phần 6 hướng dẫn ghép worker host, không phải stack voice hoàn toàn trong Docker.

## 2. Dependency và phiên bản

### Công cụ

| Thành phần | Dùng bản nào | Vai trò |
| --- | --- | --- |
| Python | Chọn 3.12; API yêu cầu >=3.12 | Backend và worker chạy trong hai venv riêng |
| uv | 0.11.3 để khớp Dockerfile.api | Cài Python/dependency, dùng uv.lock cho API |
| Node.js/npm | Node 24.x, npm đi kèm | Vite, React, build/test frontend; Dockerfile.web cũng dùng Node 24 |
| Git | Bản hỗ trợ Git thông thường | Clone/cập nhật repo |
| PowerShell | 7+ cho script voice trên Windows | Script dùng API .NET tạo token ngẫu nhiên |
| Docker | Docker Engine + Compose plugin hoặc Docker Desktop, Linux containers | Chỉ bắt buộc khi chọn Docker |
| Chrome/Edge | Trình duyệt hiện đại | Mic, AudioWorklet, WASM; cần thêm khi chạy browser E2E |
| Git Bash/curl/tar/bzip2 | Khi tải model bằng script shell trên Windows | Giải nén Zipformer .tar.bz2 |

Tải từ nguồn chính thức: [Python](https://www.python.org/downloads/), [Node.js — chọn nhánh 24](https://nodejs.org/en/download), [uv](https://docs.astral.sh/uv/getting-started/installation/), [Git](https://git-scm.com/downloads), [PowerShell](https://learn.microsoft.com/powershell/scripting/install/installing-powershell), [Docker Compose](https://docs.docker.com/compose/install/). Docker Desktop đã gồm Engine/CLI/Compose; mở Docker Desktop và chờ engine sẵn sàng trước khi chạy stack.

Ví dụ cài uv 0.11.3:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/0.11.3/install.ps1 | iex"
```

```bash
curl -LsSf https://astral.sh/uv/0.11.3/install.sh | sh
```

Mở terminal mới sau khi cài để nhận PATH. Kiểm tra:

```powershell
git --version
uv --version
node --version
npm --version
docker compose version
docker info
```

Bỏ hai lệnh Docker nếu chỉ chạy local. `docker compose version` có kết quả chưa chứng minh daemon đang chạy; `docker info` mới kiểm tra kết nối Engine.

### Thư viện ứng dụng

Nguồn chuẩn là [pyproject.toml](../pyproject.toml), [uv.lock](../uv.lock), [package.json](../services/web/package.json) và package-lock.json; không cài lẻ từng thư viện để thay thế lockfile.

| Nhóm | Dependency khai báo |
| --- | --- |
| API HTTP | FastAPI >=0.115,<1; Uvicorn >=0.30,<1; websockets >=15,<16 |
| DB/migration | SQLAlchemy >=2,<3; Alembic >=1,<2; psycopg[binary] >=3,<4 |
| Tính toán/cấu hình | SciPy >=1.18.1; PyYAML >=6.0.4 |
| Đọc ảnh | Pillow >=12.2,<13; pillow-heif >=1.8.1,<1.9 |
| Dev API | pytest >=8,<9; httpx >=0.27,<1; Ruff >=0.9,<1 |
| Web | React/React DOM 19; Recharts >=3.11.2; onnxruntime-web 1.23.2 |
| Dev web | Vite 7, TypeScript 5.9, Vitest 5, Testing Library, playwright-core >=1.65.1 |
| Worker riêng | NumPy, SciPy, soxr, sherpa-onnx >=1.12, vieneu >=3.8.4, FastAPI/Uvicorn, openai, SQLAlchemy; xem [manifest worker](../services/voice_call/pyproject.toml) |

Worker hiện không có uv.lock riêng; cài worker theo manifest là resolve dependency, chưa có mức tái lập như API dùng `--frozen`. Extra `voice` của API chỉ thêm sherpa-onnx, **không thay thế** venv worker có VieNeu.

Dependency kéo theo của VieNeu hiện dùng gồm ONNX Runtime, sea-g2p, soundfile, kaldi-native-fbank, tokenizers và Hugging Face Hub. Máy đối chiếu đang có VieNeu 3.8.6; đây là bản quan sát được, không phải lock version của worker. Tham khảo [repo VieNeu v3 Turbo](https://github.com/pnnbao97/VieNeu-TTS) theo đúng phiên bản đang cài; không áp lẫn hướng dẫn eSpeak/llama-cpp của dòng VieNeu cũ vào backend ONNX v3 Turbo hiện tại.

## 3. Chạy local: text và ảnh

### 3.1. Checkout và cài dependency

```powershell
git clone https://github.com/7poo/contest.git
cd contest
git switch main
uv python install 3.12
uv sync --python 3.12 --frozen --extra dev
```

Repo remote có thể trỏ HEAD sang master, vì vậy chọn `main` rõ ràng. Nếu đã có repo/sửa local, dùng checkout hiện có và kiểm `git status` trước khi cập nhật; không clone đè hoặc bỏ các sửa đang làm.

Terminal web, tại thư mục gốc:

```powershell
cd services/web
npm ci
```

`uv sync --frozen` và `npm ci` sử dụng lockfile đã có. Không tự sửa uv.lock hoặc đổi sang npm install để bỏ qua lỗi lệch lock.

### 3.2. Tạo cấu hình

Chỉ copy khi chưa có `.env`, sau đó mở bằng editor:

```powershell
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

Đặt các giá trị sau trong `.env` để dùng chat tự nhiên và đọc ảnh:

```dotenv
FINTWIN_DB_PATH=./fintwin.db
FINTWIN_WEB_ORIGIN=http://127.0.0.1:5173
FINTWIN_LLM_ENABLED=1
FINTWIN_LLM_PROVIDER=deepseek
FINTWIN_LLM_BASE_URL=https://api.deepseek.com
FINTWIN_LLM_MODEL=deepseek-chat
FINTWIN_DEEPSEEK_API_KEY=<key của bạn, chỉ trên server>
FINTWIN_AGENT_CORE=0
FINTWIN_AGENT_SHOW_VALUES=1
FINTWIN_REALTIME_ENABLED=0
```

Thay placeholder trước khi chạy. Khi không có key, có thể đặt LLM_ENABLED=0 để dùng nhánh xác định; **đọc ảnh vẫn cần key**. Chat ảnh hiện dùng Vision `deepseek-flash` riêng; đổi LLM_MODEL không đổi model đọc ảnh. Core toàn hệ thống vẫn thử nghiệm, giữ 0 cho cấu hình mặc định. Trong terminal, bỏ giá trị FINTWIN_DATABASE_URL/FINTWIN_POSTGRES_URL cũ nếu muốn dùng SQLite: thứ tự chọn DB là tham số ứng dụng → DATABASE_URL → POSTGRES_URL → DB_PATH.

Không đặt key, DB password hoặc worker token vào biến `VITE_*`; đây là biến được đóng vào JavaScript của browser. Không commit `.env`.

### 3.3. Khởi động hai terminal

API, từ root:

```powershell
uv run --frozen --env-file .env uvicorn fintwin.app:app --host 127.0.0.1 --port 8000 --no-access-log
```

Web, từ services/web:

```powershell
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Mở **http://127.0.0.1:5173/**. Swagger: **http://127.0.0.1:8000/docs**. Trong terminal thứ ba:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

Kết quả mong đợi `status: ok`; đây là liveness, chưa phải kiểm tra key/model. Tạo phiên demo trên web, hỏi chi tiêu tháng 10/2026, rồi thử nút **+ → chọn ảnh → Gửi**. OCR chỉ là nội dung chưa xác nhận, không tự ghi vào ledger.

API không tự nạp code mới khi chạy như trên: sửa backend thì dừng đúng terminal đó rồi chạy lại. Vite tự nạp frontend. Đổi biến VITE thì phải restart Vite; bản build phải rebuild.

## 4. Cài voice worker trên Windows

### 4.1. Venv riêng và model

Từ root, không cài dependency worker vào venv API:

```powershell
uv venv --python 3.12 services/voice_call/.venv
$voicePython = 'services/voice_call/.venv/Scripts/python.exe'
uv pip install --python $voicePython -e services/voice_call
node scripts/fetch-browser-vad.mjs
```

Script Node tải/kiểm size và SHA-256 Silero theo source frontend. Zipformer còn phải tải bằng Git Bash, từ root:

```bash
bash services/voice_call/scripts/download_models.sh
```

Thư mục mong đợi:

```text
services/voice_call/models/
  silero_vad.onnx
  sherpa-onnx-zipformer-vi-int8-2025-04-20/
```

VieNeu tải model TTS ở lần dùng đầu; cần mạng, dung lượng cache và thời gian làm nóng. Đừng đánh giá độ trễ ổn định từ lần gọi đầu.

### 4.2. Chạy CPU hoặc GPU

CPU, không cần torch/CUDA:

```powershell
.\scripts\start-voice-local.ps1 -TtsEngine turbo-fp32
```

Script khởi động worker 8021, API 8010, web 5174, tạo token worker ngẫu nhiên và DB demo **riêng trong temp**; không dùng dữ liệu SQLite của terminal API phần 3. Nó không tự tắt tiến trình đang chiếm cổng. Để chọn cổng khác:

```powershell
.\scripts\start-voice-local.ps1 -WebPort 5181 -ApiPort 8042 -WorkerPort 8043 -TtsEngine turbo-fp32
```

Trên máy đang dùng web 5180/API 8040, không coi các cổng đó là mặc định cho người cài mới. Script in URL, PID và thư mục log/temp DB; giữ lại thông tin đó để dừng đúng tiến trình khi cần. `-SkipWarmup` bỏ làm nóng nhưng lượt voice đầu có thể chậm.

GPU NVIDIA, lựa chọn đã dùng trong hướng dẫn worker (cần driver tương thích CUDA 12.8):

```powershell
$voicePython = 'services/voice_call/.venv/Scripts/python.exe'
uv pip install --python $voicePython --index https://download.pytorch.org/whl/cu128 'torch==2.8.0+cu128' 'torchaudio==2.8.0+cu128'
uv pip install --python $voicePython transformers safetensors
& $voicePython -c "import torch; print(torch.cuda.is_available())"
.\scripts\start-voice-local.ps1 -TtsEngine turbo-gpu
```

Nếu CUDA chưa sẵn sàng, dùng turbo-fp32 trước. turbo-int8 phụ thuộc tập lệnh CPU; `auto` chọn theo code nhưng không bảo đảm nhanh trên mọi máy. CLI mic/loa riêng mới cần extra sounddevice; web + HTTP worker không cần chạy voice_call.cli.

### 4.3. Linux/macOS

```bash
uv venv --python 3.12 services/voice_call/.venv
uv pip install --python services/voice_call/.venv/bin/python -e services/voice_call
bash services/voice_call/scripts/download_models.sh
```

Chạy ba terminal ở root, đặt cùng worker token riêng vào worker và API; không dùng token ví dụ bên dưới:

```bash
# Terminal 1: thay <secret> bằng chuỗi ngẫu nhiên, không commit
FINTWIN_VOICE_WORKER_TOKEN='<secret>' FINTWIN_VOICE_TTS_ENGINE=turbo-fp32 \
  services/voice_call/.venv/bin/python -m uvicorn voice_call.worker:app --host 127.0.0.1 --port 8021 --no-access-log
```

```bash
# Terminal 2, cùng secret như worker
FINTWIN_VOICE_WORKER_TOKEN='<secret>' FINTWIN_VOICE_WORKER_URL=http://127.0.0.1:8021 \
  uv run --frozen --env-file .env uvicorn fintwin.app:app --host 127.0.0.1 --port 8000 --no-access-log
```

```bash
# Terminal 3
cd services/web
VITE_FINTWIN_LOCAL_VOICE_ENABLED=1 VITE_FINTWIN_DUPLEX_VOICE_ENABLED=1 npm run dev -- --port 5173 --strictPort
```

Browser mic cần localhost hoặc HTTPS. HTTP qua IP LAN không thay thế localhost cho máy khác. Model CPU/GPU trên macOS chưa được nghiệm thu tương đương máy Windows trong repo.

## 5. Docker Compose: web, API và PostgreSQL

Không cần cài Python/Node trên host nếu chỉ chạy stack text/ảnh; chúng nằm trong image. Cần Docker Engine đang hoạt động và quyền truy cập Docker.

### 5.1. Cấu hình

Tạo `.env` từ sample như phần 3. Trong editor, đặt thêm:

```dotenv
FINTWIN_DB_PASSWORD=<mật khẩu URL-safe, nên dùng 64 ký tự hex>
FINTWIN_WEB_ORIGIN=http://127.0.0.1:8080
FINTWIN_TRUST_PROXY_HEADERS=0
FINTWIN_HOST_WEB_PORT=8080
FINTWIN_HOST_API_PORT=8000
FINTWIN_HOST_DB_PORT=5433
VITE_API_BASE_URL=/api
VITE_FINTWIN_LOCAL_VOICE_ENABLED=0
VITE_FINTWIN_DUPLEX_VOICE_ENABLED=0
```

Giữ LLM_ENABLED/key như phần 3 nếu cần chat tự nhiên/ảnh. Tạo password bằng `openssl rand -hex 32`, hoặc PowerShell 7:

```powershell
[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
```

Dán giá trị vào editor; không dùng placeholder nguyên văn. DB của Compose là PostgreSQL trong named volume, **không phải** file SQLite local. Thay password trong `.env` sau khi DB volume đã khởi tạo không tự đổi password của DB cũ.

### 5.2. Build và chạy

```powershell
docker info
docker compose --env-file .env config --quiet
docker compose --env-file .env up --build -d
docker compose ps
docker compose logs --tail 100 migrate api web
Invoke-RestMethod http://127.0.0.1:8080/api/health
```

Linux dùng `curl -fsS http://127.0.0.1:8080/api/health`. `config --quiet` kiểm cấu hình mà không in key/password ra terminal. Thứ tự: DB healthy → Alembic upgrade head hoàn tất → API healthy → web. Service migrate có trạng thái Exited (0) là bình thường.

Mở **http://127.0.0.1:8080/**; API trực tiếp **http://127.0.0.1:8000/docs**. Host DB là 127.0.0.1:5433, trong network container là db:5432. Từ web container, API là api:8000; không cấu hình browser gọi host `api` này.

### 5.3. Dừng, cập nhật và backup

```powershell
docker compose stop
docker compose start
```

Hoặc `docker compose down` để xóa container/network và giữ named volume. Xóa volume sẽ mất PostgreSQL demo đã lưu; không dùng tùy chọn xóa volume khi chỉ muốn restart.

Sau khi cập nhật code/dependency hoặc VITE flags:

```powershell
docker compose up --build -d
```

Backup không phụ thuộc cách PowerShell redirect dữ liệu nhị phân:

```powershell
docker compose exec db pg_dump -U fintwin -d fintwin -Fc -f /tmp/fintwin-backup.dump
docker compose cp db:/tmp/fintwin-backup.dump ./fintwin-backup.dump
```

Phục hồi nên thử vào DB riêng trước khi thay dữ liệu đang dùng. Không chia sẻ dump chứa thông tin phiên.

## 6. Docker + voice worker trên host

Cài venv/model worker theo phần 4. Tạo một token dịch vụ riêng và đặt cùng giá trị trong `.env` và môi trường worker. Trên Windows, chạy worker trong terminal từ root:

```powershell
$env:FINTWIN_VOICE_WORKER_TOKEN = '<secret giống trong .env>'
$env:FINTWIN_VOICE_TTS_ENGINE = 'turbo-fp32'
& services/voice_call/.venv/Scripts/python.exe -m uvicorn voice_call.worker:app --host 0.0.0.0 --port 8021 --no-access-log
```

Bind 0.0.0.0 để container tới được worker; giới hạn firewall về mạng Docker/máy cần dùng, không mở worker công khai. Worker yêu cầu bearer dịch vụ. Linux có thể bind riêng IP gateway như [deployment](deployment.md); compose đã có host.docker.internal:host-gateway.

Sửa `.env` bằng editor:

```dotenv
FINTWIN_VOICE_WORKER_URL=http://host.docker.internal:8021
FINTWIN_VOICE_WORKER_TOKEN=<cùng secret ở worker>
VITE_FINTWIN_LOCAL_VOICE_ENABLED=1
VITE_FINTWIN_DUPLEX_VOICE_ENABLED=1
```

```powershell
docker compose up --build -d
```

Các cờ VITE được đọc **lúc build**; restart container đơn thuần không bật nút gọi. Dockerfile.web tự tải model Silero và kiểm size/hash khi local voice bật; không cần copy model từ laptop vào image. Kiểm **http://127.0.0.1:8080/voice-models/silero_vad.onnx** trả 200 với application/octet-stream, rồi mở gọi trên web. Không cần OpenAI key cho luồng Zipformer/VieNeu này.

Root Nginx nhận body 6 MB (ảnh tối đa 5 MB), chờ OCR tới 65 giây giữa các lần đọc upstream và không buffer luồng audio. Worker tải/làm nóng model riêng; health của API không chứng minh worker hoặc TTS đã sẵn sàng. Worker không có endpoint health công khai; gọi internal route thiếu token phải trả 401.

Nếu muốn dùng OpenAI WebRTC thay vì local adapter: cấu hình FINTWIN_REALTIME_ENABLED=1, FINTWIN_OPENAI_API_KEY trên server và VITE_FINTWIN_REALTIME_ENABLED=1, build lại web; xem [README](../README.md#bật-thử-webrtc-local). Nên thử từng cấu hình voice riêng để không nhầm provider.

## 7. HTTPS, Railway và vận hành

### Bản đồ biến môi trường

| Biến | Đặt ở đâu | Khi nào cần |
| --- | --- | --- |
| FINTWIN_LLM_ENABLED, FINTWIN_DEEPSEEK_API_KEY | API runtime | Hiểu câu tự nhiên; key cũng dùng cho Vision |
| FINTWIN_LLM_MODEL | API runtime | Model chat, mặc định deepseek-chat; không đổi model OCR |
| FINTWIN_AGENT_CORE, FINTWIN_AGENT_SHOW_VALUES | API runtime | Thử core; default 0/1, Compose đã truyền hai biến này |
| FINTWIN_DATABASE_URL, FINTWIN_POSTGRES_URL | API runtime | DB ngoài SQLite, SQLAlchemy URL postgresql+psycopg |
| FINTWIN_DB_PATH | API runtime local | File SQLite khi không có URL DB |
| FINTWIN_DB_PASSWORD | Compose runtime | Khởi tạo PostgreSQL/kết nối; không đổi password DB cũ chỉ bằng sửa env |
| FINTWIN_VOICE_WORKER_URL | API runtime | Địa chỉ worker mà API tới được |
| FINTWIN_VOICE_WORKER_TOKEN | API + worker runtime | Cùng token, không truyền cho browser |
| FINTWIN_VOICE_TTS_ENGINE, FINTWIN_VOICE_MODELS_DIR | Worker runtime | Engine CPU/GPU và thư mục model |
| VITE_API_BASE_URL | Web build/Vite | /api mặc định |
| FINTWIN_DEV_API_ORIGIN | Tiến trình Vite dev | Proxy tới API local, không phải biến browser |
| VITE_FINTWIN_LOCAL_VOICE_ENABLED, VITE_FINTWIN_DUPLEX_VOICE_ENABLED | Web build/Vite | Mic local và cuộc gọi; đặt cả hai bằng 1 để có nút gọi |
| FINTWIN_REALTIME_ENABLED, FINTWIN_OPENAI_API_KEY | API runtime | Spike WebRTC OpenAI riêng |
| VITE_FINTWIN_REALTIME_ENABLED | Web build/Vite | Bật adapter WebRTC phía browser |

- Một host Linux + domain: [docs/deployment.md](deployment.md). Dùng profile deploy để thêm Caddy, mở 80/443 và đặt đúng domain/origin. Mic trên điện thoại qua mạng cần HTTPS.
- Railway + worker laptop: [deploy/README.md](../deploy/README.md), các file variables.example không chứa secret thật. Tunnel đổi URL phải cập nhật API runtime. Không chạy tunnel nếu chưa chủ động triển khai kiểu này.
- Giữ một API process/replica cho bản hiện tại: replay, hạn ngạch và một phần state voice nằm trong memory. Không thêm --workers nhiều tiến trình mà chưa xử lý shared state.

## 8. Kiểm tra sau cài

Từ root:

```powershell
uv run --frozen --extra dev python -m pytest -q
uv run --frozen --extra dev ruff check .
```

Nếu full suite có lần dừng tiến triển, có thể chẩn đoán với `-o faulthandler_timeout=60`; đây không phải cách bỏ qua test. Frontend, trong services/web:

```powershell
npm test
npm run typecheck
npm run build
```

Docker tests: `docker compose --profile test run --rm --build api-tests`. Test browser có app đang chạy và Chrome/Edge; từ services/web:

```powershell
$env:WEB_URL = 'http://127.0.0.1:5174/'
node e2e/voice-call-ux.spec.mjs
node e2e/voice-noise.spec.mjs
```

Voice UX cần local/duplex đã bật; noise test cần model VAD được phục vụ đúng. Các bài này dùng tín hiệu giả lập, không thay nghiệm thu mic/loa thật. Đường test chat cũ có thể còn giả định endpoint/cổng khác; xem HANDOFF/release gates trước khi coi mọi browser script là đã tái nghiệm thu.

## 9. Lỗi thường gặp

| Triệu chứng | Kiểm tra/cách xử lý |
| --- | --- |
| Docker báo không thấy dockerDesktopLinuxEngine | Mở Docker Desktop, chọn Linux containers, chờ `docker info` thành công |
| Compose báo thiếu DB_PASSWORD | Điền password thật trong .env; không sửa uv.lock hoặc DB để vượt lỗi |
| Cổng đã dùng | Chọn HOST_* ports khác; với Vite dùng --strictPort và chỉnh DEV_API_ORIGIN nếu API đổi cổng |
| Web chạy nhưng gọi API sai cổng | Terminal Vite đặt FINTWIN_DEV_API_ORIGIN=http://127.0.0.1:PORT rồi restart Vite; không dùng host container ở browser |
| Đổi .env nhưng hành vi không đổi | Restart API; restart Vite hoặc rebuild web image cho VITE flags |
| Không thấy nút gọi | Cần cả LOCAL_VOICE_ENABLED=1 và DUPLEX_VOICE_ENABLED=1 ở web, sau đó restart/rebuild |
| Chỉ gửi thủ công, không tự gửi câu nói | Kiểm /voice-models/silero_vad.onnx, content-type, size/hash; dev cần file trong services/voice_call/models |
| Mic bị chặn/không mở | Kiểm quyền browser, đúng thiết bị, localhost/HTTPS; dùng tai nghe khi thử ngắt lời |
| STT/TTS 401/502 | Worker đang chạy chưa? URL từ container phải là host.docker.internal; worker/API phải cùng token |
| Worker báo thiếu encoder/decoder/joiner | Tải Zipformer và kiểm FINTWIN_VOICE_MODELS_DIR, không trỏ nhầm model của API extra voice |
| TTS chậm hoặc CPU int8 lỗi | Thử turbo-fp32; GPU cần đúng torch/driver; làm nóng trước demo, không tăng số worker tùy tiện |
| Ảnh 413/422 | Tối đa 5 MB, ảnh đọc được, không quá 8192 px/chiều hoặc 40 triệu pixel |
| Ảnh 502/503 hoặc không có câu trả lời model | Kiểm key/server/network/quota; đọc detail OCR đã lọc, file vẫn giữ để gửi lại |
| /health ok nhưng chat/ảnh/voice lỗi | Health chỉ kiểm sống; thử từng chức năng trên phiên demo mới |
| Auth/snapshot 401/409 sau đổi DB | Phiên browser có thể thuộc DB cũ; tạo phiên demo mới, không chỉnh tay DB/token |

## 10. Phạm vi đã kiểm cho tài liệu

Đối chiếu manifest, Dockerfile, Compose, Vite, worker/script và API thực tế. Máy viết tài liệu có Docker CLI/Compose nhưng **Docker Engine chưa chạy**; chỉ xác nhận được Compose config và các kiểm tra không cần daemon, chưa build/up stack container trong lượt này. Không đánh dấu Docker/HTTPS/voice GPU là đã nghiệm thu chỉ từ hướng dẫn. Kết quả test ứng dụng và các lệnh kiểm thực tế được ghi tại [HANDOFF](../HANDOFF.md) và [release-gates](release-gates.md).
