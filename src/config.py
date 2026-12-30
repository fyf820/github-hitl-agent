"""从 .env 读取配置；任何情况下都不要打印 PAT / token。"""

import os
from dotenv import load_dotenv

load_dotenv()


def get_config() -> dict[str, str]:
    keys = (
        "GITHUB_READ_PAT",
        "GITHUB_WRITE_PAT",
        "SANDBOX_REPO",
        "DATABASE_URL",
        "APPROVAL_TOKEN",
    )
    return {k: os.getenv(k, "") for k in keys}
