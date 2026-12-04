"""平台适配层：统一封装真实平台 HTTP 接口。"""

from crossborder.platform.client import PlatformAPIError, PlatformClient

__all__ = ["PlatformAPIError", "PlatformClient"]
