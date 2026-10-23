from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    discord_token: SecretStr = SecretStr("")
    discord_guild_id: int = 0
    discord_channel_id: int = 0
    discord_allowed_role_ids: str = ""
    sakura_api_key: SecretStr = SecretStr("")
    sakura_model: str = "gpt-oss-120b"
    sakura_base_url: str = "https://api.ai.sakura.ad.jp/v1"
    llm_monthly_request_limit: int = 2500
    llm_input_tokens: int = 24000
    llm_output_tokens: int = 12000
    google_token_file: Path = Path("secrets/google-token.json")
    drive_folder_id: str = "10x-OwRzUAQDTqyUyLcksR9CG6PD31Tod"
    drive_template_id: str = "1A68g7UEl8KznjDkc4EUTvNfYCb24Po0V"
    drive_recordings_folder_id: str = "1AdUEPFOlGEk2VDIr6rVLffyz8grtLCQd"
    data_dir: Path = Path("data")
    timezone: str = "Asia/Tokyo"
    poll_seconds: int = 60
    meet_auto_recording: bool = False
    whisper_model: str = "large-v3-turbo"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    max_audio_mb: int = 2048

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        ZoneInfo(value)
        return value

    @field_validator("poll_seconds", "max_audio_mb", "llm_monthly_request_limit")
    @classmethod
    def positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("must be positive")
        return value

    @field_validator("llm_input_tokens")
    @classmethod
    def input_budget(cls, value: int) -> int:
        if not 4000 <= value <= 90000:
            raise ValueError("LLM_INPUT_TOKENS must be between 4000 and 90000")
        return value

    @property
    def role_ids(self) -> set[int]:
        return {int(x.strip()) for x in self.discord_allowed_role_ids.split(",") if x.strip()}

    def validate_runtime(self) -> None:
        if not self.discord_token.get_secret_value() or not self.sakura_api_key.get_secret_value():
            raise ValueError("DISCORD_TOKEN and SAKURA_API_KEY are required")
        if not self.discord_guild_id or not self.discord_channel_id or not self.role_ids:
            raise ValueError("Discord guild, channel and allowed role IDs are required")
        if not self.google_token_file.is_file():
            raise ValueError("Google OAuth token file is missing; run minutes-oauth")
        if self.llm_input_tokens + self.llm_output_tokens > 110000:
            raise ValueError("LLM input/output budgets leave insufficient context headroom")
