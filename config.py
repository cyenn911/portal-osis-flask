import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "kunci-rahasia-osis-smk-2026")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"

    MYSQL_HOST = os.environ.get("MYSQL_HOST", "localhost")
    MYSQL_PORT = int(os.environ.get("MYSQL_PORT") or 3306)
    MYSQL_USER = os.environ.get("MYSQL_USER", "osis_user")
    MYSQL_PASSWORD = os.environ.get("MYSQL_PASSWORD", "OsisSmk2026!")
    MYSQL_DATABASE = os.environ.get("MYSQL_DATABASE", "db_osis")

    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")
