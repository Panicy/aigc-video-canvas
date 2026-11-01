"""集中配置：环境变量统一校验，缺失关键项直接抛错退出。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- 运行环境 ----
    app_env: Literal["dev", "test", "prod"] = "dev"
    debug: bool = True
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    frontend_origin: str = "http://127.0.0.1:5273"

    # ---- 数据库 ----
    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_name: str = "ai_drama"
    db_user: str = "ai_drama"
    db_password: str
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_echo: bool = False

    # ---- 安全 ----
    jwt_secret: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_ttl_min: int = 30
    refresh_token_ttl_days: int = 14
    encryption_key: str = Field(min_length=16)

    # ---- 存储 ----
    storage_root: Path = Path("./data")
    storage_quota_gb: int = 50

    # ---- 供应商 ----
    xibapi_base_url: str = "https://xibapi.com"
    xibapi_api_key: str = ""
    comp_share_base_url: str = "https://cp.compshare.cn"
    comp_share_api_key: str = ""

    # ---- LLM ----
    # 模型 / 供应商 / 地址的默认值都在这里（不放 .env，避免环境变量覆盖导致 model 与 provider 不匹配）。
    # Key 与 base_url 存 DB（管理后台 → 供应商），这里只留兜底默认值。
    llm_base_url: str = "https://maas-api.cn-huabei-1.xf-yun.com/v2"
    llm_api_key: str = ""
    llm_model: str = "spark-x2.6"
    # Agent 用哪个供应商（PROVIDER_SPECS 的 key）。默认 xunfei（讯飞 spark-x2.6）。
    # 改回 "deepseek" 即切回 DeepSeek，同时改 llm_base_url/llm_model 匹配。两家都是 OpenAI 兼容协议。
    llm_provider: str = "xunfei"
    llm_timeout_s: int = 120
    # Agent 单轮最多几次工具往返（防死循环烧 token）
    # 整集创作要 12+ 次调用（剧本→分镜→质检→画布），8 轮必然截断；
    # 40 轮够一口气写完一集再留汇报余量
    agent_max_tool_rounds: int = 40
    # 装配给 LLM 的技能上下文预算（字符）。超了按优先级裁剪，不截半句话
    agent_context_char_budget: int = 24000

    # ---- 技能 ----
    skill_import_roots: str = ""

    @field_validator("storage_root", mode="after")
    @classmethod
    def _abs_storage_root(cls, v: Path) -> Path:
        return v if v.is_absolute() else (BACKEND_ROOT / v).resolve()

    @property
    def database_url(self) -> str:
        return (
            f"mysql+asyncmy://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"
        )

    @property
    def skill_import_root_list(self) -> list[Path]:
        if not self.skill_import_roots.strip():
            return []
        return [Path(p.strip()).expanduser() for p in self.skill_import_roots.split(",") if p.strip()]

    @property
    def skills_root(self) -> Path:
        """技能包落地目录。和资产分开放，清理资产时不会误删技能。"""
        return self.storage_root / "skills"

    @property
    def storage_quota_bytes(self) -> int:
        return self.storage_quota_gb * 1024**3


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


settings = get_settings()
