#!/usr/bin/env python3
"""Forward 127.0.0.1:PORT in the root network namespace to 127.0.0.1:PORT inside a named netns.

Run as root. The listening sockets are made first (root namespace), then the process joins the
target namespace, so every outgoing connection is made inside it. Single thread (asyncio), because
setns only moves the calling thread.
usage: nsbridge.py NETNS PORT|LOCAL:REMOTE [...]
"""
import asyncio
import os
import socket
import sys


async def pipe(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            writer.close()
        except OSError:
            pass


def handler(port):
    async def handle(r1, w1):
        try:
            r2, w2 = await asyncio.open_connection("127.0.0.1", port)
        except OSError:
            w1.close()
            return
        await asyncio.gather(pipe(r1, w2), pipe(r2, w1))
    return handle


async def main(netns, ports):
    socks = []
    for local, port in ports:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", local))
        s.listen(64)
        s.setblocking(False)
        socks.append(((local, port), s))
    fd = os.open("/run/netns/%s" % netns, os.O_RDONLY)
    os.setns(fd, os.CLONE_NEWNET)
    os.close(fd)
    servers = [await asyncio.start_server(handler(port[1]), sock=s) for port, s in socks]
    print("bridging %s into netns %s" % (", ".join("%d->%d" % p for p, _ in socks), netns), flush=True)
    await asyncio.gather(*(srv.serve_forever() for srv in servers))


if __name__ == "__main__":
    pairs = []
    for arg in sys.argv[2:]:
        a, _, b = arg.partition(":")
        pairs.append((int(a), int(b or a)))
    asyncio.run(main(sys.argv[1], pairs))
