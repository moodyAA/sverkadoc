from os import getenv
from pathlib import Path


class Settings:
    database_url = getenv("DATABASE_URL", "postgresql+psycopg://root@127.0.0.1:5432/sverkadoc")
    storage_dir = Path(getenv("STORAGE_DIR", "./data/uploads"))
    max_upload_bytes = int(getenv("MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
    max_upload_total_bytes = 100 * 1024 * 1024


settings = Settings()
