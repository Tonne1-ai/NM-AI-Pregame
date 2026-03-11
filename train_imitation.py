#!/usr/bin/env python3
"""
Imitation Learning (Behavioral Cloning) for Grocery Bot.
Collect (state, action) from heuristic, train policy with cross-entropy.
"""

import argparse
import os
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn

from bot import GroceryBot
from env_grocery import GroceryEnv
from eval_baseline import ACTION_NAME_TO_IDX, heuristic_actions_to_simulator
from simulator import GrocerySimulator


class ImitationActor(nn.Module):
    """Actor-only policy (same architecture as MAPPO actor)."""

    def __init__(self, obs_dim: int = 64, n_actions: int = 7, hidden: int = 128):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(obs_dim, hidden),
            nn.ReLU(),
            nn.Linear(hidden, hidden),
            nn.ReLU(),
            nn.Linear(hidden, n_actions),
        )

    def forward(self, obs: torch.Tensor) -> torch.Tensor:
        return self.net(obs)


def collect_expert_data(
    map_path: str,
    max_rounds: int,
    n_episodes: int,
    obs_dim: int = 64,
    seed: int = 42,
):
    """Collect (obs, action) pairs from heuristic bot."""
    sim = GrocerySimulator(
        map_path=map_path,
        max_rounds=max_rounds,
        item_respawn_rounds=2,
        seed=seed,
    )
    env = GroceryEnv(
        map_path=map_path,
        max_rounds=max_rounds,
        item_respawn_rounds=2,
        obs_dim=obs_dim,
        seed=seed,
    )
    heuristic = GroceryBot(ws_url="wss://dummy")

    obs_list = []
    action_list = []

    for ep in range(n_episodes):
        state = sim.reset()
        for _ in range(max_rounds - 1):
            if state["round"] >= max_rounds:
                break

            actions_list = heuristic.decide_actions(state)
            actions_dict = heuristic_actions_to_simulator(actions_list)

            for bot in state["bots"]:
                bid = bot["id"]
                obs = env._get_obs(bid, state)
                action_idx = actions_dict.get(bid, 4)
                obs_list.append(obs)
                action_list.append(action_idx)

            state, _, term, trunc, _ = sim.step(actions_dict)
            if term or trunc:
                break

        if (ep + 1) % 10 == 0:
            print(f"  Collected episode {ep + 1}/{n_episodes}")

    return np.stack(obs_list, dtype=np.float32), np.array(action_list, dtype=np.int64)


ACTION_NAMES = [
    "move_up", "move_down", "move_left", "move_right", "wait", "pick_up", "drop_off",
]


def compute_class_weights(actions: np.ndarray, n_actions: int = 7) -> torch.Tensor:
    """Inverse frequency weights: weight[c] = n_samples / (n_actions * count[c])."""
    n_samples = len(actions)
    counts = np.bincount(actions, minlength=n_actions).astype(np.float64)
    counts = np.maximum(counts, 1.0)  # avoid div by zero
    weights = n_samples / (n_actions * counts)
    return torch.FloatTensor(weights)


def build_oversampled_indices(
    actions: np.ndarray,
    oversample_factor: int,
    rare_actions: tuple = (5, 6),
) -> np.ndarray:
    """Indices with rare actions (pick_up, drop_off) repeated oversample_factor times."""
    n_samples = len(actions)
    indices = list(np.arange(n_samples))
    for i in range(n_samples):
        if actions[i] in rare_actions:
            for _ in range(oversample_factor - 1):
                indices.append(i)
    return np.array(indices, dtype=np.int64)


def train(
    obs: np.ndarray,
    actions: np.ndarray,
    obs_dim: int = 64,
    n_actions: int = 7,
    hidden: int = 128,
    lr: float = 3e-4,
    epochs: int = 20,
    batch_size: int = 512,
    out_path: str = "models/imitation.pt",
    device: torch.device | None = None,
    use_class_weights: bool = True,
    oversample_factor: int = 5,
):
    """Train imitation policy with cross-entropy loss (optional class weights + oversampling)."""
    device = device or torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = ImitationActor(obs_dim=obs_dim, n_actions=n_actions, hidden=hidden).to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)

    n_samples = len(obs)
    class_weights = None
    if use_class_weights:
        class_weights = compute_class_weights(actions, n_actions).to(device)

    for epoch in range(epochs):
        indices = build_oversampled_indices(actions, oversample_factor)
        np.random.shuffle(indices)
        total_loss = 0
        n_batches = 0

        for start in range(0, len(indices), batch_size):
            end = min(start + batch_size, len(indices))
            idx = indices[start:end]

            obs_b = torch.FloatTensor(obs[idx]).to(device)
            act_b = torch.LongTensor(actions[idx]).to(device)

            logits = model(obs_b)
            loss = nn.functional.cross_entropy(
                logits, act_b, weight=class_weights
            )

            optimizer.zero_grad()
            loss.backward()
            optimizer.step()

            total_loss += loss.item()
            n_batches += 1

        avg_loss = total_loss / max(1, n_batches)
        print(f"  Epoch {epoch + 1}/{epochs} loss: {avg_loss:.4f}")

    Path(os.path.dirname(out_path)).mkdir(parents=True, exist_ok=True)
    torch.save({"model": model.state_dict()}, out_path)
    print(f"Saved to {out_path}")
    return model


def main():
    parser = argparse.ArgumentParser(description="Imitation Learning for Grocery Bot")
    parser.add_argument("--episodes", type=int, default=100, help="Episodes to collect")
    parser.add_argument("--max-rounds", type=int, default=500, help="Rounds per episode")
    parser.add_argument("--epochs", type=int, default=20, help="Training epochs")
    parser.add_argument("--batch-size", type=int, default=512, help="Batch size")
    parser.add_argument("--out", type=str, default="models/imitation.pt", help="Output model path")
    parser.add_argument("--map", type=str, default="map_snapshot.json", help="Map path")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--oversample-factor", type=int, default=5, help="Oversample pick_up/drop_off this many times")
    parser.add_argument("--no-class-weights", action="store_true", help="Disable class weights (debug)")
    args = parser.parse_args()

    base_dir = os.path.dirname(os.path.abspath(__file__))
    map_path = args.map
    if not os.path.isabs(map_path):
        map_path = os.path.join(base_dir, map_path)

    out_path = args.out
    if not os.path.isabs(out_path):
        out_path = os.path.join(base_dir, out_path)

    print("=" * 60)
    print("Imitation Learning - Collecting expert data")
    print("=" * 60)
    print(f"Episodes: {args.episodes}, Max rounds: {args.max_rounds}")
    print()

    obs, actions = collect_expert_data(
        map_path=map_path,
        max_rounds=args.max_rounds,
        n_episodes=args.episodes,
        seed=args.seed,
    )
    print(f"Collected {len(obs)} samples")

    # Action distribution
    n_actions = 7
    counts = np.bincount(actions, minlength=n_actions)
    print("Action distribution:")
    for a in range(n_actions):
        pct = 100.0 * counts[a] / len(actions) if len(actions) else 0
        print(f"  {ACTION_NAMES[a]}: {counts[a]} ({pct:.1f}%)")
    print()

    print("Training...")
    train(
        obs=obs,
        actions=actions,
        epochs=args.epochs,
        batch_size=args.batch_size,
        out_path=out_path,
        use_class_weights=not args.no_class_weights,
        oversample_factor=args.oversample_factor,
    )
    print("=" * 60)


if __name__ == "__main__":
    main()
