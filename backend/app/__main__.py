"""python -m app  -> run the API server with settings from the environment / .env"""
import uvicorn

from .config import get_config

if __name__ == "__main__":
    cfg = get_config()
    uvicorn.run("app.main:app", host=cfg.api_host, port=cfg.api_port, log_level=cfg.log_level.lower())
