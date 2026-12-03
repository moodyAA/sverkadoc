# Backend СверкаДок

## Запуск локально

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
uvicorn app.main:app --reload --port 8000
```

По умолчанию приложение подключается к локальной PostgreSQL-базе `sverkadoc`
под пользователем `root` без пароля. Для другого подключения задайте
`DATABASE_URL`, например `postgresql+psycopg://root@127.0.0.1:5432/sverkadoc`.

Загруженные PDF сохраняются в `data/uploads`; для другого пути задайте
`STORAGE_DIR`. Ограничение размера файла задаёт `MAX_UPLOAD_BYTES`.

Документация OpenAPI доступна по `/docs`, API — по `/api/v1`.
