from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    PROJECT_NAME: str = "SentinelX"
    DATABASE_URL: str = "sqlite:///./sentinelx_v4.db" 
    OPENAI_API_KEY: str = ""  # set in Backend/.env (never commit keys)
    CORS_ORIGINS: list[str] = ["*"]

    class Config:
        env_file = ".env"

settings = Settings()
