import yaml
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().with_name("config.yaml")

class Config:
    def __init__(self):
        self.refresh()

    def refresh(self):
        with CONFIG_PATH.open(encoding="utf-8") as f:
            values = yaml.safe_load(f) or {}
        if not isinstance(values, dict):
            raise ValueError("config.yaml 顶层必须是映射")
        self.__dict__.clear()
        self.__dict__.update(values)
        return self


config = Config()
