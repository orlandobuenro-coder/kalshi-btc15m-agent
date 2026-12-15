from dataclasses import dataclass
import os
from dotenv import load_dotenv

load_dotenv()

@dataclass(frozen=True)
class Config:
    env: str = os.getenv("KALSHI_ENV", "demo").lower()
    api_key_id: str = os.getenv("KALSHI_API_KEY_ID", "")
    private_key_path: str = os.getenv("KALSHI_PRIVATE_KEY_PATH", "")
    dry_run: bool = os.getenv("DRY_RUN", "true").lower() == "true"
    signal_mode: str = os.getenv("SIGNAL_MODE", "observe").lower()
    max_daily_loss: float = float(os.getenv("MAX_DAILY_LOSS_USD", "10"))
    max_contracts: int = int(os.getenv("MAX_CONTRACTS_PER_ORDER", "1"))
    max_open_orders: int = int(os.getenv("MAX_OPEN_ORDERS", "1"))

    @property
    def base_url(self) -> str:
        if self.env != "demo":
            raise RuntimeError("Safety stop: this project only permits KALSHI_ENV=demo")
        return "https://external-api.demo.kalshi.co/trade-api/v2"

    def validate(self) -> None:
        if self.env != "demo":
            raise RuntimeError("Safety stop: demo environment required.")
        if self.max_daily_loss <= 0 or self.max_daily_loss > 10:
            raise RuntimeError("Safety stop: daily loss cap must be > $0 and <= $10.")
        if self.max_contracts < 1 or self.max_contracts > 1:
            raise RuntimeError("Safety stop: this starter permits at most 1 contract per order.")
        if self.max_open_orders < 1 or self.max_open_orders > 1:
            raise RuntimeError("Safety stop: this starter permits at most 1 open order.")
        if self.signal_mode != "observe":
            raise RuntimeError("Safety stop: only SIGNAL_MODE=observe is implemented.")
        if not self.dry_run:
            raise RuntimeError("Safety stop: DRY_RUN must remain true in this starter.")
