"""
Kjør PPO-trening med progresjonsrapport og stopp-signal.
Brukes fra API (tråd) for «Tren bot» på nettsiden.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPLIKA = Path(__file__).resolve().parent.parent.parent
if str(REPLIKA) not in sys.path:
    sys.path.insert(0, str(REPLIKA))


def run_training(
    difficulty: str,
    phase: str,
    timesteps: int,
    progress: dict,
    stop_event=None,
    chunk_steps: int = 5000,
):
    """
    phase: "max_score" (fase 1 – oppnå maks poeng) eller "min_steps" (fase 2 – samme poeng på færrest steg).
    progress: dict som oppdateres under trening (running, step, total_steps, last_score, last_steps, max_score, history).
    stop_event: threading.Event(); set() for å stoppe.
    """
    progress["running"] = True
    progress["error"] = None
    progress["step"] = 0
    progress["total_steps"] = timesteps
    progress["phase"] = phase
    progress["difficulty"] = difficulty
    progress["last_score"] = None
    progress["last_steps"] = None
    progress["max_score"] = None
    progress["history"] = []
    progress["episode_count"] = 0

    try:
        from stable_baselines3 import PPO
        from stable_baselines3.common.vec_env import DummyVecEnv
        from stable_baselines3.common.callbacks import BaseCallback
    except ImportError as e:
        progress["running"] = False
        progress["error"] = "Mangler stable_baselines3: pip install stable-baselines3"
        return

    from replika.packages.rl.env import GroceryBotEnv
    from replika.packages.shared.store import get_best_score, set_best_score, set_best_policy_kind

    if GroceryBotEnv is None:
        progress["running"] = False
        progress["error"] = "Mangler gymnasium"
        return

    step_penalty = 0.02 if phase == "min_steps" else 0.0

    class ProgressCallback(BaseCallback):
        def _on_step(self) -> bool:
            dones = self.locals.get("dones", [])
            infos = self.locals.get("infos", [])
            for i, done in enumerate(dones):
                if done and i < len(infos):
                    info = infos[i]
                    score = info.get("score")
                    max_s = info.get("max_score")
                    ep_steps = info.get("episode_steps")
                    if score is not None:
                        progress["last_score"] = score
                        progress["last_steps"] = ep_steps
                        progress["max_score"] = max_s
                        progress["episode_count"] = progress.get("episode_count", 0) + 1
                        # Hvis en faktisk episode slår best-score, oppdater med en gang.
                        updated_live = set_best_score(
                            difficulty,
                            int(score),
                            source="train_episode",
                            extra={"phase": phase},
                        )
                        if updated_live:
                            set_best_policy_kind(difficulty, "rl")
                            progress["best_updated"] = True
                            progress["prev_best"] = get_best_score(difficulty)
                        hist = progress.get("history", [])
                        hist.append({"score": score, "steps": ep_steps, "max_score": max_s})
                        if len(hist) > 100:
                            hist.pop(0)
                        progress["history"] = hist
            progress["step"] = self.n_calls
            return True

    def make_env():
        return GroceryBotEnv(
            difficulty=difficulty,
            seed=42,
            complete_both_orders=True,
            step_penalty=step_penalty,
        )

    env = DummyVecEnv([make_env])
    model = PPO(
        "MultiInputPolicy",
        env,
        verbose=0,
        n_steps=2048,
        batch_size=256,
        learning_rate=3e-4,
        gamma=0.99,
        gae_lambda=0.95,
    )
    callback = ProgressCallback()

    remaining = timesteps
    while remaining > 0 and (stop_event is None or not stop_event.is_set()):
        chunk = min(chunk_steps, remaining)
        model.learn(total_timesteps=chunk, callback=callback)
        remaining -= chunk
        progress["step"] = timesteps - remaining

    progress["running"] = False
    if stop_event and stop_event.is_set():
        progress["stopped"] = True
        return

    # Eval og lagring
    eval_env = GroceryBotEnv(
        difficulty=difficulty,
        seed=123,
        complete_both_orders=True,
        step_penalty=step_penalty,
    )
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
    progress["eval_score"] = best_eval
    progress["best_updated"] = updated
    progress["prev_best"] = prev_best


def run_training_continuous(
    difficulty: str,
    progress: dict,
    stop_event=None,
    chunk_steps: int = 20_000,
    eval_every_cycles: int = 2,
):
    """
    Kontinuerlig natt-trening:
    - Laster eksisterende modell hvis den finnes
    - Trener i sykluser (fase 1 og fase 2)
    - Evaluerer og lagrer periodisk
    - Stopper kun når stop_event settes
    """
    progress["running"] = True
    progress["error"] = None
    progress["mode"] = "night_mock_continuous"
    progress["phase"] = "max_score"
    progress["difficulty"] = difficulty
    progress["step"] = 0
    progress["total_steps"] = None
    progress["episode_count"] = 0
    progress["history"] = []
    progress["cycles"] = 0
    progress["night_started"] = True

    try:
        from stable_baselines3 import PPO
        from stable_baselines3.common.vec_env import DummyVecEnv
        from stable_baselines3.common.callbacks import BaseCallback
    except ImportError:
        progress["running"] = False
        progress["error"] = "Mangler stable_baselines3: pip install stable-baselines3"
        return

    from replika.packages.rl.env import GroceryBotEnv
    from replika.packages.shared.store import get_best_score, set_best_score, set_best_policy_kind

    if GroceryBotEnv is None:
        progress["running"] = False
        progress["error"] = "Mangler gymnasium"
        return

    class ProgressCallback(BaseCallback):
        def _on_step(self) -> bool:
            dones = self.locals.get("dones", [])
            infos = self.locals.get("infos", [])
            for i, done in enumerate(dones):
                if done and i < len(infos):
                    info = infos[i]
                    score = info.get("score")
                    max_s = info.get("max_score")
                    ep_steps = info.get("episode_steps")
                    if score is not None:
                        progress["last_score"] = score
                        progress["last_steps"] = ep_steps
                        progress["max_score"] = max_s
                        progress["episode_count"] = progress.get("episode_count", 0) + 1
                        updated_live = set_best_score(
                            difficulty,
                            int(score),
                            source="night_train_episode",
                            extra={"phase": progress.get("phase", "max_score")},
                        )
                        if updated_live:
                            set_best_policy_kind(difficulty, "rl")
                            progress["best_updated"] = True
                        hist = progress.get("history", [])
                        hist.append({"score": score, "steps": ep_steps, "max_score": max_s})
                        if len(hist) > 100:
                            hist.pop(0)
                        progress["history"] = hist
            return True

    def make_env(step_penalty: float):
        return DummyVecEnv(
            [
                lambda: GroceryBotEnv(
                    difficulty=difficulty,
                    seed=42,
                    complete_both_orders=True,
                    step_penalty=step_penalty,
                    randomize_seed_on_reset=True,
                )
            ]
        )

    def evaluate(model, step_penalty: float) -> int:
        eval_env = GroceryBotEnv(
            difficulty=difficulty,
            seed=123,
            complete_both_orders=True,
            step_penalty=step_penalty,
            randomize_seed_on_reset=True,
        )
        best_eval = -1
        for _ in range(5):
            obs, _ = eval_env.reset()
            done = False
            while not done:
                action, _ = model.predict(obs, deterministic=True)
                obs, _, term, trunc, _ = eval_env.step(action)
                done = term or trunc
            if eval_env._state:
                best_eval = max(best_eval, eval_env._state.score)
        return best_eval

    save_dir = REPLIKA / "data" / "best_bots" / difficulty
    save_dir.mkdir(parents=True, exist_ok=True)
    model_path = save_dir / "model.zip"

    # Start i fase 1
    current_phase = "max_score"
    current_penalty = 0.01
    env = make_env(current_penalty)
    if model_path.exists():
        model = PPO.load(str(model_path), env=env)
    else:
        model = PPO(
            "MultiInputPolicy",
            env,
            verbose=0,
            n_steps=2048,
            batch_size=256,
            learning_rate=3e-4,
            gamma=0.99,
            gae_lambda=0.95,
        )

    callback = ProgressCallback()
    cycles = 0
    total_steps = 0
    while stop_event is None or not stop_event.is_set():
        # Veksle mellom fase 1 og 2 per syklus for å kombinere mål
        current_phase = "max_score" if cycles % 2 == 0 else "min_steps"
        current_penalty = 0.01 if current_phase == "max_score" else 0.02
        progress["phase"] = current_phase
        model.set_env(make_env(current_penalty))
        model.learn(total_timesteps=chunk_steps, callback=callback, reset_num_timesteps=False)
        total_steps += chunk_steps
        cycles += 1
        progress["step"] = total_steps
        progress["cycles"] = cycles

        if cycles % eval_every_cycles == 0:
            eval_score = evaluate(model, current_penalty)
            model.save(str(model_path))
            prev_best = get_best_score(difficulty)
            updated = set_best_score(difficulty, eval_score, source="night_mock_continuous", extra={"eval_episodes": 5})
            set_best_policy_kind(difficulty, "rl")
            progress["eval_score"] = eval_score
            progress["best_updated"] = updated
            progress["prev_best"] = prev_best

    progress["running"] = False
    progress["stopped"] = True
