#!/usr/bin/env python3
"""
Evaluate MAPPO and heuristic bot on the local simulator.
Compares scores to establish baseline.
"""

import argparse
import glob
import os
import re
import sys

import numpy as np
import torch

from bot import GroceryBot
from env_grocery import GroceryEnv
from simulator import GrocerySimulator, WAIT, PICK_UP, DROP_OFF

# Map action names to indices (matches simulator.py)
ACTION_NAME_TO_IDX = {
    "move_up": 0,
    "move_down": 1,
    "move_left": 2,
    "move_right": 3,
    "wait": 4,
    "pick_up": 5,
    "drop_off": 6,
}


def heuristic_actions_to_simulator(actions: list) -> dict:
    """Convert GroceryBot action list to simulator action dict."""
    result = {}
    for a in actions:
        bid = a["bot"]
        name = a["action"]
        result[bid] = ACTION_NAME_TO_IDX.get(name, WAIT)
    return result


def run_heuristic_bot(sim: GrocerySimulator, max_rounds: int) -> int:
    """Run heuristic bot in simulator, return final score."""
    bot = GroceryBot(ws_url="wss://dummy")  # URL not used for decide_actions
    state = sim.reset()

    for _ in range(max_rounds - 1):
        if state["round"] >= max_rounds:
            break
        actions_list = bot.decide_actions(state)
        actions_dict = heuristic_actions_to_simulator(actions_list)
        state, _, term, trunc, _ = sim.step(actions_dict)
        if term or trunc:
            break

    return state["score"]


def run_mappo_policy(env: GroceryEnv, model_path: str, max_rounds: int, device) -> int:
    """Run trained MAPPO policy in env, return final score."""
    from train_mappo import ActorCritic

    state_dict = torch.load(model_path, map_location=device, weights_only=False)
    model = ActorCritic(
        obs_dim=env.obs_dim,
        n_actions=7,
        n_agents=env.num_bots,
        hidden=128,
    ).to(device)
    model.load_state_dict(state_dict["model"])
    model.eval()

    obs_dict, _ = env.reset()

    for _ in range(max_rounds - 1):
        if len(env.agents) == 0:
            break
        agent_names = list(obs_dict.keys())

        agent_obs_list = [obs_dict[a] for a in agent_names]
        obs_batch = np.stack(agent_obs_list)
        global_obs = obs_batch.flatten()

        obs_t = torch.FloatTensor(obs_batch).to(device)
        global_t = torch.FloatTensor(global_obs).unsqueeze(0).expand(len(agent_names), -1).to(device)

        with torch.no_grad():
            actions, _, _, _ = model.get_action(obs_t, global_t, deterministic=True)

        actions_dict = {a: int(actions[i].item()) for i, a in enumerate(agent_names)}
        obs_dict, _, _, _, infos = env.step(actions_dict)

    return env.sim._state.get("score", 0)


def run_imitation_policy(sim: GrocerySimulator, model_path: str, max_rounds: int) -> int:
    """Run imitation policy in simulator (with hybrid overrides), return final score."""
    bot = GroceryBot(ws_url="wss://dummy", imitation_model_path=model_path)
    state = sim.reset()

    for _ in range(max_rounds - 1):
        if state["round"] >= max_rounds:
            break
        actions_list = bot.decide_actions(state)
        if not actions_list:
            break
        actions_dict = heuristic_actions_to_simulator(actions_list)
        state, _, term, trunc, _ = sim.step(actions_dict)
        if term or trunc:
            break

    return state["score"]


def run_random_policy(sim: GrocerySimulator, max_rounds: int, seed: int = 42) -> int:
    """Run random policy in simulator, return final score."""
    import random
    random.seed(seed)
    state = sim.reset()

    for _ in range(max_rounds - 1):
        if state["round"] >= max_rounds:
            break
        actions = {b["id"]: random.randint(0, 6) for b in state["bots"]}
        state, _, term, trunc, _ = sim.step(actions)
        if term or trunc:
            break

    return state["score"]


def eval_all_models(models_dir: str, map_path: str, max_rounds: int, n_runs: int = 1) -> str:
    """Evaluate all mappo_ep*.pt in models_dir. Returns path to best model."""
    pattern = os.path.join(models_dir, "mappo_ep*.pt")
    files = sorted(glob.glob(pattern), key=lambda f: _episode_num(f))
    if not files:
        print("No mappo_ep*.pt models found in", models_dir)
        return ""

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    env = GroceryEnv(map_path=map_path, max_rounds=max_rounds, item_respawn_rounds=2)

    best_path = ""
    best_score = -1
    results = []

    for path in files:
        name = os.path.basename(path)
        scores = []
        for run in range(n_runs):
            score = run_mappo_policy(env, path, max_rounds, device)
            scores.append(score)
        avg = sum(scores) / len(scores)
        results.append((name, avg))
        is_best = avg > best_score or (avg == best_score and _episode_num(path) > _episode_num(best_path or ""))
        marker = "  <-- BEST" if is_best else ""
        if is_best:
            best_score = avg
            best_path = path
        print(f"  {name}: {avg:.1f}{marker}")

    print()
    if best_path:
        print(f"Best model: {os.path.basename(best_path)} (score {best_score:.1f})")
    return best_path


def _episode_num(path: str) -> int:
    m = re.search(r"mappo_ep(\d+)\.pt", path)
    return int(m.group(1)) if m else 0


def main():
    parser = argparse.ArgumentParser(description="Evaluate Grocery Bot policies")
    parser.add_argument("--eval-all", action="store_true", help="Evaluate all MAPPO models in models/")
    parser.add_argument("--mappo", type=str, help="Path to single MAPPO model to evaluate")
    parser.add_argument("--imitation", type=str, help="Path to imitation model to evaluate")
    parser.add_argument("--map", type=str, default=None, help="Path to map JSON (default: map_snapshot.json)")
    parser.add_argument("--max-rounds", type=int, default=200, help="Max rounds per eval")
    parser.add_argument("--runs", type=int, default=1, help="Runs per model when using --eval-all")
    parser.add_argument("--seed", type=int, default=None, help="Random seed for simulator (e.g. 7005 for Nightmare)")
    parser.add_argument("--heuristic-runs", type=int, default=1, help="Run heuristic N times with seeds seed, seed+1, ...; print average")
    args = parser.parse_args()

    base_dir = os.path.dirname(os.path.abspath(__file__))
    map_path = args.map or os.path.join(base_dir, "map_snapshot.json")
    models_dir = os.path.join(base_dir, "models")

    if args.eval_all:
        print("=" * 60)
        print("Evaluating all MAPPO models")
        print("=" * 60)
        print(f"Models dir: {models_dir}")
        print(f"Max rounds: {args.max_rounds}")
        print()
        best = eval_all_models(models_dir, map_path, args.max_rounds, args.runs)
        print("=" * 60)
        return

    if args.mappo:
        if not os.path.exists(args.mappo):
            print(f"Error: Model not found: {args.mappo}")
            sys.exit(1)
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        env = GroceryEnv(map_path=map_path, max_rounds=args.max_rounds, item_respawn_rounds=2)
        score = run_mappo_policy(env, args.mappo, args.max_rounds, device)
        print(f"MAPPO ({args.mappo}): {score}")
        return

    if args.imitation:
        imp_path = args.imitation
        if not os.path.isabs(imp_path):
            imp_path = os.path.join(base_dir, imp_path)
        if not os.path.exists(imp_path):
            print(f"Error: Model not found: {imp_path}")
            sys.exit(1)
        sim = GrocerySimulator(map_path=map_path, max_rounds=args.max_rounds, item_respawn_rounds=2)
        score = run_imitation_policy(sim, imp_path, args.max_rounds)
        print(f"Imitation ({args.imitation}): {score}")
        return

    # Default: baseline comparison
    print("=" * 60)
    print("Grocery Bot Simulator - Baseline Evaluation")
    print("=" * 60)
    print(f"Map: {map_path}")
    print(f"Max rounds: {args.max_rounds}")
    if args.seed is not None:
        print(f"Seed: {args.seed}")
    print()

    # Heuristic: single run or multi-run with seeds for verification
    if args.heuristic_runs > 1:
        base_seed = args.seed if args.seed is not None else 7005
        scores_heuristic = []
        for i in range(args.heuristic_runs):
            sim = GrocerySimulator(
                map_path=map_path, max_rounds=args.max_rounds, item_respawn_rounds=2, seed=base_seed + i
            )
            scores_heuristic.append(run_heuristic_bot(sim, args.max_rounds))
        score_heuristic = sum(scores_heuristic) / len(scores_heuristic)
        std_heuristic = np.std(scores_heuristic) if len(scores_heuristic) > 1 else 0.0
        print(f"Heuristic bot score ({args.heuristic_runs} runs, seed {base_seed}-{base_seed + args.heuristic_runs - 1}): {score_heuristic:.1f} ± {std_heuristic:.1f}")
    else:
        sim_kw = dict(map_path=map_path, max_rounds=args.max_rounds, item_respawn_rounds=2)
        if args.seed is not None:
            sim_kw["seed"] = args.seed
        sim = GrocerySimulator(**sim_kw)
        score_heuristic = run_heuristic_bot(sim, args.max_rounds)
        print(f"Heuristic bot score: {score_heuristic}")

    sim = GrocerySimulator(map_path=map_path, max_rounds=args.max_rounds, item_respawn_rounds=2)
    score_random = run_random_policy(sim, args.max_rounds)
    print(f"Random policy score:  {score_random}")

    default_model = os.path.join(models_dir, "mappo_ep200.pt")
    if os.path.exists(default_model):
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        env = GroceryEnv(map_path=map_path, max_rounds=args.max_rounds, item_respawn_rounds=2)
        score_mappo = run_mappo_policy(env, default_model, args.max_rounds, device)
        print(f"MAPPO policy score:   {score_mappo}")
    else:
        print("MAPPO model not found (run train_mappo.py first)")

    imitation_model = os.path.join(models_dir, "imitation.pt")
    if os.path.exists(imitation_model):
        sim = GrocerySimulator(map_path=map_path, max_rounds=args.max_rounds, item_respawn_rounds=2)
        score_imitation = run_imitation_policy(sim, imitation_model, args.max_rounds)
        print(f"Imitation policy score: {score_imitation}")
    else:
        print("Imitation model not found (run train_imitation.py first)")

    print()
    print("=" * 60)


if __name__ == "__main__":
    main()
