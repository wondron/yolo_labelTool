from __future__ import annotations

from app.bootstrap.application import create_app
from app.core.config.settings import load_settings


settings = load_settings()
app = create_app(settings)


if __name__ == "__main__":
    import uvicorn

    # 抽帧线程和文件锁都在本进程里：只能跑一个进程，不要加 workers。
    uvicorn.run("main:app", host=settings.application.host, port=settings.application.port, reload=True)
