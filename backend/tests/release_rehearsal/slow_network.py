"""A network between a client and the rehearsal server: every byte arrives later, and it can go silent.

Used by rehearse_data_release.py, because a production database is a network away and the import makes
thousands of round trips. It carries the encrypted connection as it is, so certificate checks stay real.
"""

import asyncio
import threading


class SlowNetwork:
    def __init__(self, port: int, target: int, round_trip_ms: float) -> None:
        self.port, self._target, self._delay = port, target, round_trip_ms / 2000
        self.silent = False
        self._loop = asyncio.new_event_loop()
        self._ready, self._stop = threading.Event(), asyncio.Event()
        self._thread = threading.Thread(target=lambda: self._loop.run_until_complete(self._run()), daemon=True)

    async def _run(self) -> None:
        async with await asyncio.start_server(self._connect, "localhost", self.port) as server:
            self._ready.set()
            await self._stop.wait()
            server.close()
            server.close_clients()
            await asyncio.sleep(self._delay * 2 + 0.2)  # what was sent still arrives, the end included

    async def _connect(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        there, back = await asyncio.open_connection("localhost", self._target)
        await asyncio.gather(self._carry(reader, back), self._carry(there, writer))

    async def _carry(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        def deliver(data: bytes) -> None:
            if self.silent or writer.is_closing():
                return
            if data:
                writer.write(data)
            else:
                writer.close()

        while True:
            try:
                data = await reader.read(65536)
            except OSError:
                data = b""
            self._loop.call_later(self._delay, deliver, data)
            if not data:
                return

    def __enter__(self) -> SlowNetwork:
        self._thread.start()
        if not self._ready.wait(5):
            raise RuntimeError(f"port {self.port} is not available")
        return self

    def __exit__(self, *_error: object) -> None:
        self.silent = False
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(10)
