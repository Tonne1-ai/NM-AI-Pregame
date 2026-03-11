#!/usr/bin/env python3
"""
Capture first game state from WebSocket and save to map_snapshot.json.
Use for offline pathfinding analysis.
"""

import asyncio
import json
import ssl
import sys

import websockets


async def capture(ws_url: str, output_path: str = "map_snapshot.json"):
    """Connect, receive first game_state, save to file, disconnect."""
    print(f"Connecting to {ws_url[:60]}...")
    ssl_context = ssl.create_default_context()
    ssl_context.check_hostname = False
    ssl_context.verify_mode = ssl.CERT_NONE

    async with websockets.connect(ws_url, ssl=ssl_context) as ws:
        async for message in ws:
            data = json.loads(message)
            if data.get("type") == "game_state":
                with open(output_path, "w") as f:
                    json.dump(data, f, indent=2)
                print(f"Saved game state (round {data['round']}) to {output_path}")
                print(f"  Grid: {data['grid']['width']}x{data['grid']['height']}")
                print(f"  Bots: {len(data['bots'])}, Items: {len(data['items'])}")
                drop_off = data.get("drop_off_zones", [data.get("drop_off")])
                print(f"  Drop-offs: {len(drop_off)}")
                return
            if data.get("type") == "game_over":
                print("Received game_over before game_state - no map captured")
                return


def main():
    if len(sys.argv) < 2:
        print("Usage: python capture_map.py <websocket_url> [output.json]")
        print("\nExample:")
        print('  python capture_map.py "wss://game.ainm.no/ws?token=..."')
        print('  python capture_map.py "wss://..." map_nightmare.json')
        sys.exit(1)
    ws_url = sys.argv[1]
    output_path = sys.argv[2] if len(sys.argv) > 2 else "map_snapshot.json"
    if not ws_url.startswith("wss://"):
        print("Error: WebSocket URL must start with wss://")
        sys.exit(1)
    asyncio.run(capture(ws_url, output_path))


if __name__ == "__main__":
    main()
