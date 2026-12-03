# Triển khai FinTwin Live qua HTTPS

Nếu cần dependency hoặc các bước cài từ đầu trước khi deploy, xem [hướng dẫn local/voice/Docker](installation.md). Compose chạy web/API/PostgreSQL; worker audio chạy riêng. Dockerfile.web đóng gói Silero có kiểm hash khi bật local voice; không cần mount model thủ công trong cấu hình này.

Hướng dẫn này chạy toàn bộ web React, API FastAPI, PostgreSQL, migration Alembic và Caddy trên một máy Linux có Docker Compose. Caddy nhận HTTPS công khai và proxy tới Nginx trong container web; Nginx chuyển `/api/*` tới FastAPI. API và PostgreSQL không mở cổng ra mạng công cộng.

Đây là bản demo trên dữ liệu tài chính tổng hợp. Không dùng để nhận dữ liệu tài chính cá nhân thật hoặc thay hệ thống đã có sao lưu, giám sát, xác thực người dùng và kiểm thử bảo mật. Chỉ chạy một API instance vì một phần giới hạn tốc độ và trạng thái hội thoại đang nằm trong bộ nhớ của tiến trình.

## Điều kiện trước khi chạy

- Một máy Linux có Docker Engine và Docker Compose v2.
- Một tên miền trỏ bản ghi A về IP máy chủ. Nếu có bản ghi AAAA, địa chỉ IPv6 đó cũng phải trỏ đúng máy.
- Firewall cho phép TCP 80 và 443 từ Internet; UDP 443 có thể mở để bật HTTP/3.
- Git checkout của repository trên máy chủ.

## Cấu hình

Tạo file cấu hình riêng trên máy chủ. Không commit file này:

```sh
cp .env.example .env
chmod 600 .env
```

Trong `.env`, đặt các giá trị sau:

```dotenv
FINTWIN_DB_PASSWORD=<64 ký tự hex ngẫu nhiên>
FINTWIN_DOMAIN=app.example.com
FINTWIN_WEB_ORIGIN=https://app.example.com
FINTWIN_TRUST_PROXY_HEADERS=1
```

Tạo mật khẩu URL-safe bằng `openssl rand -hex 32`, rồi dán kết quả vào `FINTWIN_DB_PASSWORD`. Dạng hex tránh lỗi khi Compose đặt mật khẩu trong URL kết nối PostgreSQL. `FINTWIN_TRUST_PROXY_HEADERS=1` chỉ dùng ở cấu hình này: Caddy là reverse proxy đầu tiên và bỏ qua các header chuyển tiếp không đáng tin từ client; Nginx chuyển tiếp địa chỉ client tới API để giới hạn tạo phiên. Nếu đặt CDN hoặc load balancer trước Caddy, cấu hình dải proxy đáng tin cho Caddy trước. Giữ API không thể truy cập trực tiếp từ Internet. Xem [quy tắc header của Caddy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy).

Các tính năng có gọi nhà cung cấp bên ngoài tắt mặc định. Nếu muốn bật LLM DeepSeek, đặt key server-side trong `.env`, rồi đặt `FINTWIN_LLM_ENABLED=1`. Không đưa API key vào bất kỳ biến `VITE_*` nào. WebRTC cũng tắt mặc định; để bật phải đặt đồng thời `FINTWIN_REALTIME_ENABLED=1`, `VITE_FINTWIN_REALTIME_ENABLED=1` và `FINTWIN_OPENAI_API_KEY`, sau đó build lại web. Theo dõi quota/chi phí provider và kiểm tra trên thiết bị thật trước khi bật cho người dùng.

Compose này chưa khởi động worker Zipformer/VieNeu. Để giữ STT/TTS nội bộ, cài dependencies và model theo [hướng dẫn worker](../services/voice_call/README.md#worker-audio-riêng-cho-api-fintwin), rồi chạy worker trên host tại địa chỉ gateway riêng của Docker. Lấy địa chỉ đó và chạy worker trong `services/voice_call`:

```sh
DOCKER_GATEWAY_IP=$(docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}')
FINTWIN_VOICE_WORKER_TOKEN='<cùng bearer secret trong .env>' \
  uv run uvicorn voice_call.worker:app --host "$DOCKER_GATEWAY_IP" --port 8021 --no-access-log
```

Trong `.env`, đặt `FINTWIN_VOICE_WORKER_URL=http://host.docker.internal:8021`, cùng giá trị `FINTWIN_VOICE_WORKER_TOKEN`, và `VITE_FINTWIN_LOCAL_VOICE_ENABLED=1`. Compose ánh xạ `host.docker.internal` tới gateway host để container API tới worker; worker chỉ bind địa chỉ bridge, không được bind cổng Internet. Sau đó rebuild `api` và `web`. Worker chưa có service trong Compose này, vì vậy cần giữ nó chạy riêng và không publish cổng 8021.

## Khởi động và kiểm tra

Chạy từ thư mục gốc repository sau khi DNS và `.env` sẵn sàng:

```sh
docker compose --profile deploy config --quiet
docker compose --profile deploy up --build -d
docker compose --profile deploy ps
```

Profile `deploy` thêm Caddy vào stack hiện có. Caddy tự lấy và gia hạn chứng chỉ TLS qua ACME; các named volume của Caddy giữ chứng chỉ/cấu hình qua lần khởi động lại. Không xóa các volume này khi cập nhật. DNS, cổng 80/443 và volume ghi được là các điều kiện để cấp chứng chỉ; xem [tài liệu Automatic HTTPS của Caddy](https://caddyserver.com/docs/automatic-https) khi cần chẩn đoán.

Kiểm tra từ máy chủ hoặc máy khác:

```sh
curl -fsS https://app.example.com/
curl -fsS https://app.example.com/api/health
```

Trang web và API phải trả lời qua HTTPS. API `/health` được đưa ra ngoài dưới đường dẫn `/api/health`; không cần mở cổng 8000 công khai.

## Cập nhật, dữ liệu và vận hành

Trước bản cập nhật có migration, tạo backup PostgreSQL:

```sh
docker compose --profile deploy exec -T db pg_dump -U fintwin -d fintwin > fintwin-backup.sql
```

Sau khi lấy code mới, rebuild và khởi động lại stack. Compose chạy service `migrate` trước khi API nhận traffic:

```sh
docker compose --profile deploy up --build -d
docker compose --profile deploy ps
```

`docker compose --profile deploy down` dừng dịch vụ nhưng giữ database và chứng chỉ. Tránh `docker compose --profile deploy down -v` nếu cần giữ dữ liệu. Sao lưu file dump và `.env` bằng cơ chế an toàn của máy chủ; không đưa chúng vào repository. Xem lỗi khởi động bằng `docker compose --profile deploy logs caddy migrate api`.

Compose chỉ cung cấp named volume cho dữ liệu, chưa có lịch backup, cảnh báo dung lượng, phục hồi tự động hay triển khai nhiều replica. Cần kiểm thử HTTPS trên thiết bị thứ hai và đánh giá các gate còn mở trong [release-gates.md](release-gates.md) trước khi gọi đây là bản phát hành.
