"""Lets the network in to one port that only this computer can reach.

Runs apart from the list, as "python -m switchon.relay <socket> <port> <pid>", and
ends when that process does.
"""

import asyncio
import contextlib
import socket
import sys
from asyncio import StreamReader, StreamWriter
from pathlib import Path


async def relay(server: socket.socket, port: int, pid: int) -> None:
    async def connect(reader: StreamReader, writer: StreamWriter) -> None:
        for host in ("127.0.0.1", "::1"):
            with contextlib.suppress(OSError):
                there, back = await asyncio.open_connection(host, port)
                with contextlib.closing(writer), contextlib.closing(back):
                    await asyncio.gather(copy(reader, back), copy(there, writer))
                return
        writer.close()

    listening = await asyncio.start_server(connect, sock=server)
    while Path(f"/proc/{pid}").exists():
        await asyncio.sleep(1)
    listening.close()


async def copy(source: StreamReader, target: StreamWriter) -> None:
    try:
        while data := await source.read(65536):
            target.write(data)
            await target.drain()
        target.write_eof()
    except OSError:
        target.close()


if __name__ == "__main__":
    fd, port, pid = map(int, sys.argv[1:])
    asyncio.run(relay(socket.socket(fileno=fd), port, pid))
