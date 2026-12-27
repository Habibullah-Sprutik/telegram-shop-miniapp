from pathlib import Path
from typing import Annotated
from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent

DEFAULT_ADMIN_PASSWORD = "change-me-in-env"
DEFAULT_JWT_SECRET = "dev-only-secret-change-in-production-env-immediately"
# Пароли и ключи из примеров и локальной разработки, с которыми боевой сервер стартовать не должен
WEAK_ADMIN_PASSWORDS = {DEFAULT_ADMIN_PASSWORD, "orexa-local-dev-pass"}
WEAK_JWT_SECRETS = {
    DEFAULT_JWT_SECRET,
    "change-this-to-a-long-random-secret-key-at-least-32-chars",
    "local-dev-jwt-secret-key-for-orexa-mac-testing-2026",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    bot_token: str = ""
    enable_bot_polling: bool = True
    bot_username: str = "orexa_shop_bot"
    webapp_public_url: str = "http://localhost:5173"

    # Мессенджер MAX (единая витрина + уведомления покупателю)
    max_bot_token: str = ""
    max_bot_username: str = "orexa_max_bot"
    max_api_base_url: str = "https://platform-api2.max.ru"
    max_webhook_secret: str = ""
    enable_max_webhook_registration: bool = True

    admin_tg_ids: Annotated[list[int], NoDecode] = []
    admin_login: str = "admin"
    admin_password: str = DEFAULT_ADMIN_PASSWORD
    admin_require_tg_2fa: bool = False
    jwt_secret_key: str = DEFAULT_JWT_SECRET
    jwt_expire_hours: int = 24 * 7

    database_url: str = f"sqlite+aiosqlite:///{BACKEND_DIR / 'data' / 'orexa.db'}"

    tbank_terminal_key: str = ""
    tbank_secret_key: str = ""

    # None = демо-оплата разрешена только вне production; True/False переопределяет явно
    allow_demo_payments: bool | None = None
    unpaid_order_ttl_minutes: int = 60
    ozon_unpaid_ttl_minutes: int = 24 * 60
    max_open_unpaid_orders: int = 5

    @field_validator("admin_tg_ids", mode="before")
    @classmethod
    def parse_admin_tg_ids(cls, value: object) -> list[int]:
        if value is None or value == "":
            return []
        if isinstance(value, int):
            return [value]
        if isinstance(value, list):
            return [int(x) for x in value]
        if isinstance(value, str):
            cleaned = value.strip().lstrip("[").rstrip("]")
            parts = [p.strip() for p in cleaned.split(",") if p.strip()]
            return [int(p) for p in parts]
        return []


    def demo_payments_allowed(self) -> bool:
        if self.allow_demo_payments is not None:
            return self.allow_demo_payments
        return self.app_env != "production"

    def validate_production_settings(self) -> None:
        """В боевом режиме сервер не стартует со слабыми секретами из примеров."""
        if self.app_env != "production":
            return
        problems: list[str] = []
        if self.admin_password in WEAK_ADMIN_PASSWORDS or len(self.admin_password) < 12:
            problems.append("ADMIN_PASSWORD (нужен уникальный пароль от 12 символов)")
        if self.jwt_secret_key in WEAK_JWT_SECRETS or len(self.jwt_secret_key) < 32:
            problems.append("JWT_SECRET_KEY (нужна случайная строка от 32 символов)")
        if problems:
            raise RuntimeError("APP_ENV=production, но не заданы безопасные значения: " + "; ".join(problems))

    def get_max_webhook_secret(self) -> str:
        if self.max_webhook_secret.strip():
            return self.max_webhook_secret.strip()
        import hashlib
        raw = f"orexa-max-wh:{self.jwt_secret_key}:{self.max_bot_token}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    def get_live_webapp_url(self) -> str:
        tunnel_file = BACKEND_DIR / "data" / "live_tunnel_url.txt"
        if self.app_env == "development" and tunnel_file.exists():
            try:
                import json
                import os

                raw = tunnel_file.read_text(encoding="utf-8").strip()
                if raw.startswith("{"):
                    meta = json.loads(raw)
                    pid = int(meta.get("pid") or 0)
                    url = str(meta.get("url") or "").strip()
                    if pid > 0 and url.startswith("https://"):
                        os.kill(pid, 0)  # Проверяем, что процесс туннеля реально жив
                        return url.rstrip("/")
            except (OSError, ValueError, ProcessLookupError):
                pass
        return self.webapp_public_url.strip().rstrip("/")


settings = Settings()
