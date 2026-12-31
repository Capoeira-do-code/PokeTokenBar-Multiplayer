"""Private subprocess of test-internet.sh. The invitation stays in an anonymous pipe."""
import signal
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poketokenbar.game import Game
from poketokenbar.interop import invite
from poketokenbar.interop.cloudflared import CloudflaredError, CloudflaredManager
from poketokenbar.interop.model import Inventory
from poketokenbar.multiplayer_store import MultiplayerStore
from poketokenbar.pokedata import Pokedex
from poketokenbar.trade_controller import TradeController


class LoopbackBridge:
    """Exercise the same HTTP handshake offline, with no external listener."""
    tunnel = None

    def start(self, port):
        self.tunnel = SimpleNamespace(url=f"http://127.0.0.1:{port}", is_running=True)
        return self.tunnel

    def stop(self):
        self.tunnel = None


def run(folder):
    game = Game(Pokedex(folder / "cache"), folder / "save.json")
    store = MultiplayerStore(folder, game, "Desktop test")
    store.initialize_game(0)
    game.candies = 2
    store.capture_refresh(100)
    game.save()
    manager = (LoopbackBridge() if sys.argv[1] == "loopback"
               else CloudflaredManager(sys.argv[2] if len(sys.argv) > 2 else None))
    trade = TradeController(store, lambda: 100, tunnel_manager=manager)

    def wait_for(phase, condition):
        deadline = time.monotonic() + 55
        while time.monotonic() < deadline:
            snap = trade.snapshot()
            if condition(snap):
                return
            if snap.error or not trade.is_active():
                raise RuntimeError(phase)
            time.sleep(.04)
        raise TimeoutError(phase)

    try:
        if sys.argv[1] in ("desktop", "loopback"):
            print(trade.host_remote(), flush=True)
        else:
            code = sys.stdin.readline().strip()
            assert invite.decode(code).endpoint.startswith("https://")
            trade.join(code)
        wait_for("connect", lambda s: s.peer_supports_items)
        assert not trade.snapshot().code
        trade.set_offer([], 10, Inventory(rare_candy=1))
        wait_for("offer", lambda s: s.peer_offer_tokens == 25 and s.peer_offer_items.mint == 1)
        trade.lock_offer()
        wait_for("ready", lambda s: s.peer_locked and s.self_locked)
        trade.confirm()
        wait_for("finish", lambda s: s.committed and not trade.is_active())
        assert len(store.trade_history) == 1 and game.currency(100) == 115
        assert game.mints == 1 and game.candies == 1
        assert manager.tunnel is None
        print(store.trade_history[0].trade_id, flush=True)
    finally:
        trade.close()


if __name__ == "__main__":
    def stop(*_):
        raise SystemExit(1)

    signal.signal(signal.SIGTERM, stop)
    try:
        with tempfile.TemporaryDirectory(prefix="ptb-desktop-") as directory:
            run(Path(directory))
    except Exception as error:
        # Never echo third-party network errors that may contain credentials.
        phase = str(error) if str(error) in ("connect", "offer", "ready", "finish") else "session"
        if isinstance(error, CloudflaredError) and "temporarily limited" in str(error):
            print("Cloudflare rate limit reached before issuing a code.", file=sys.stderr)
        else:
            print(f"Desktop test failed during {phase} ({type(error).__name__})", file=sys.stderr)
        sys.exit(1)
