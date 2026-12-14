import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_SHRINKAGE_GAMES = 30


@dataclass(frozen=True)
class Settings:
    database_path: Path
    cors_origins: tuple[str, ...] = ()
    shrinkage_games: int = DEFAULT_SHRINKAGE_GAMES
    openrouter_key: str = field(default="", repr=False)
    openrouter_model: str = "openrouter/free"
    opendota_key: str = field(default="", repr=False)

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(Path.cwd() / ".env")
        shrinkage_games = int(os.getenv("SHRINKAGE_GAMES", str(DEFAULT_SHRINKAGE_GAMES)))
        if shrinkage_games < 0:
            raise ValueError("SHRINKAGE_GAMES must be nonnegative.")
        return cls(
            database_path=Path(os.getenv("DATABASE_PATH", "creepstat.sqlite3")),
            cors_origins=tuple(
                origin.strip()
                for origin in os.getenv("CORS_ORIGINS", "").split(",")
                if origin.strip()
            ),
            shrinkage_games=shrinkage_games,
            openrouter_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
            openrouter_model=os.getenv("OPENROUTER_MODEL", "openrouter/free"),
            opendota_key=os.getenv("OPENDOTA_API_KEY", "").strip(),
        )
