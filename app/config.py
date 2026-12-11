from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    app_env: str = "development"
    app_name: str = "Internal IT Helpdesk"
    database_url: str = "postgresql+psycopg://helpdesk:localdevchange@localhost:5432/helpdesk"
    session_secret: str = "local-only-change-this-secret"
    base_url: str = "http://localhost:8000"
    entra_client_id: str = ""
    entra_client_secret: str = ""
    entra_tenant_id: str = ""
    entra_redirect_uri: str = "http://localhost:8000/auth/callback"
    entra_admin_group_id: str = ""
    demo_auth_enabled: bool = True
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

settings = Settings()
def entra_configured():
    return all([settings.entra_client_id, settings.entra_client_secret, settings.entra_tenant_id])
