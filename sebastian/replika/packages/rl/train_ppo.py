"""
PPO-trening for Replika – boten lærer å fullføre de to første bestillingene best mulig.
Oppdaterer automatisk beste bot i store ved bedre eval-score.
Kjør: python -m replika.packages.rl.train_ppo
      python -m replika.packages.rl.train_ppo medium   (3 bots, som ekte API)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPLIKA = Path(__file__).resolve().parent.parent.parent
if str(REPLIKA) not in sys.path:
    sys.path.insert(0, str(REPLIKA))


def main():
    parser = argparse.ArgumentParser(description="Tren bot på å fullføre begge ordre (active + preview).")
    parser.add_argument("difficulty", nargs="?", default="medium", help="easy, medium, hard (default: medium)")
    parser.add_argument("--timesteps", type=int, default=200_000, help="Antall treningsteg (default 200000)")
    args = parser.parse_args()
    difficulty = args.difficulty.strip().lower()

    try:
        from stable_baselines3 import PPO
        from stable_baselines3.common.vec_env import DummyVecEnv
    except ImportError:
        print("Installer: pip install stable-baselines3")
        return
    from replika.packages.rl.env import GroceryBotEnv
    from replika.packages.shared.store import get_best_score, set_best_score, set_best_policy_kind

    if GroceryBotEnv is None:
        print("Installer: pip install gymnasium")
        return

    print("Trener på difficulty=%s – målet er å fullføre begge ordre (active + preview)." % difficulty)
    env = DummyVecEnv([lambda: GroceryBotEnv(difficulty=difficulty, seed=42, complete_both_orders=True)])
    model = PPO(
        "MultiInputPolicy",
        env,
        verbose=1,
        n_steps=2048,
        batch_size=256,
        learning_rate=3e-4,
        gamma=0.99,
        gae_lambda=0.95,
    )
    model.learn(total_timesteps=args.timesteps)

    # Eval: kjør noen episoder og ta beste score
    eval_env = GroceryBotEnv(difficulty=difficulty, seed=123, complete_both_orders=True)
    best_eval = -1
    for _ in range(5):
        obs, _ = eval_env.reset()
        done = False
        while not done:
            action, _ = model.predict(obs, deterministic=True)
            obs, _, term, trunc, info = eval_env.step(action)
            done = term or trunc
        if eval_env._state:
            best_eval = max(best_eval, eval_env._state.score)

    save_dir = REPLIKA / "data" / "best_bots" / difficulty
    save_dir.mkdir(parents=True, exist_ok=True)
    model.save(str(save_dir / "model.zip"))

    prev_best = get_best_score(difficulty)
    updated = set_best_score(difficulty, best_eval, source="local_training", extra={"eval_episodes": 5})
    set_best_policy_kind(difficulty, "rl")
    print("Eval score:", best_eval, "| Beste:", prev_best, "->", get_best_score(difficulty))
    if updated:
        print("Beste %s-bot oppdatert i store. Brukes i WS og mot ekte API." % difficulty)
    print("Modell lagret i", save_dir / "model.zip")
