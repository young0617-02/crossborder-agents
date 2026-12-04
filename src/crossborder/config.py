"""全局配置：统一从环境变量 / .env 读取。"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """应用配置。

    环境变量统一使用 ``CB_`` 前缀，例如 ``CB_PORT=9763``。
    """

    model_config = SettingsConfigDict(env_file=".env", env_prefix="CB_", extra="ignore")

    app_name: str = "crossborder-agents"
    port: int = 9763
    default_market: str = "US"

    # 存储后端：memory 零依赖，postgres 落库（审计与跨进程恢复）
    store_backend: Literal["memory", "postgres"] = "memory"
    # 默认不含密码；真实凭据只写在本机 .env 中，不进入版本库
    database_url: str = "postgresql://root@127.0.0.1:5927/crossborder_agents"

    # 图检查点后端：memory 随进程丢失；postgres 支持重启后恢复进行中的任务
    checkpointer_backend: Literal["memory", "postgres"] = "memory"

    # LLM（OpenAI 兼容接口）：api_key 为空时全部决策回退到确定性策略
    llm_provider: str = "openai"
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-chat"
    llm_timeout: float = 30.0

    # 平台真实接口（可配置适配层）：base_url 为空时 MCP Server 使用示例数据
    platform_base_url: str = ""
    platform_token: str = ""
    platform_timeout: float = 10.0


@lru_cache
def get_settings() -> Settings:
    """返回进程内单例配置。"""

    return Settings()
