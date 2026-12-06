# ChatGPT Connector

ChatGPT (web and desktop) does not support local `stdio` plugins or `http://127.0.0.1` endpoints.
It connects over **HTTPS + OAuth 2.1 (RFC 9728)** using `APP_MODE=live` ([Dockerfile](../../Dockerfile), [deploy/compose.yaml](../../deploy/compose.yaml)), which is planned for the cloud-hosting milestone.
