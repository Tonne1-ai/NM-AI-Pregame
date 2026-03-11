#!/usr/bin/env python3
"""
MAPPO (Multi-Agent PPO) training for Grocery Bot.
Uses shared policy + centralized value (CTDE).
"""

import os
import random
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.distributions import Categorical

from env_grocery import GroceryEnv


class ActorCritic(nn.Module):
    """Shared actor-critic for all agents. Centralized value uses concatenated obs."""

    def __init__(self, obs_dim: int, n_actions: int, n_agents: int, hidden: int = 128):
        super().__init__()
        self.obs_dim = obs_dim
        self.n_actions = n_actions
        self.n_agents = n_agents

        # Shared feature extractor
        self.actor = nn.Sequential(
            nn.Linear(obs_dim, hidden),
            nn.ReLU(),
            nn.Linear(hidden, hidden),
            nn.ReLU(),
            nn.Linear(hidden, n_actions),
        )

        # Centralized critic: input = concat of all agent obs
        self.critic = nn.Sequential(
            nn.Linear(obs_dim * n_agents, hidden * 2),
            nn.ReLU(),
            nn.Linear(hidden * 2, hidden),
            nn.ReLU(),
            nn.Linear(hidden, 1),
        )

    def forward(self, obs: torch.Tensor, global_obs: torch.Tensor):
        logits = self.actor(obs)
        value = self.critic(global_obs)
        return logits, value

    def get_action(self, obs: torch.Tensor, global_obs: torch.Tensor, deterministic=False):
        logits, value = self.forward(obs, global_obs)
        dist = Categorical(logits=logits)
        if deterministic:
            action = dist.probs.argmax(dim=-1)
        else:
            action = dist.sample()
        log_prob = dist.log_prob(action)
        return action, log_prob, value.squeeze(-1), dist.entropy()

    def evaluate(self, obs: torch.Tensor, global_obs: torch.Tensor, actions: torch.Tensor):
        logits, value = self.forward(obs, global_obs)
        dist = Categorical(logits=logits)
        log_prob = dist.log_prob(actions)
        entropy = dist.entropy()
        return log_prob, value.squeeze(-1), entropy


def compute_gae(
    rewards: list,
    values: list,
    dones: list,
    gamma: float = 0.99,
    gae_lambda: float = 0.95,
):
    """Compute Generalized Advantage Estimation."""
    advantages = []
    last_gae = 0
    for t in reversed(range(len(rewards))):
        if t == len(rewards) - 1:
            next_value = 0.0
        else:
            next_value = values[t + 1]
        delta = rewards[t] + gamma * next_value * (1 - dones[t]) - values[t]
        last_gae = delta + gamma * gae_lambda * last_gae * (1 - dones[t])
        advantages.insert(0, last_gae)
    returns = [a + v for a, v in zip(advantages, values)]
    return advantages, returns


def train(
    map_path: str = "map_snapshot.json",
    max_rounds: int = 500,
    obs_dim: int = 64,
    n_agents: int = 20,
    n_actions: int = 7,
    hidden: int = 128,
    lr: float = 3e-4,
    gamma: float = 0.99,
    gae_lambda: float = 0.95,
    clip_eps: float = 0.2,
    value_coef: float = 0.5,
    entropy_coef: float = 0.01,
    n_steps: int = 2048,
    n_epochs: int = 4,
    batch_size: int = 512,
    n_episodes: int = 5000,
    save_every: int = 100,
    seed: int = 42,
):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)

    env = GroceryEnv(map_path=map_path, max_rounds=max_rounds, obs_dim=obs_dim, seed=seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    model = ActorCritic(obs_dim, n_actions, n_agents, hidden).to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=lr)

    Path("models").mkdir(exist_ok=True)

    episode_rewards = []
    episode_scores = []

    for ep in range(n_episodes):
        obs_dict, _ = env.reset(seed=seed + ep)
        agent_names = list(obs_dict.keys())

        all_obs = []
        all_global_obs = []
        all_actions = []
        all_log_probs = []
        all_values = []
        all_rewards = []
        all_dones = []

        step_rewards = []

        for step in range(n_steps):
            agent_obs_list = []
            for a in agent_names:
                o = obs_dict[a]
                agent_obs_list.append(o)

            obs_batch = np.stack(agent_obs_list)
            global_obs = obs_batch.flatten()

            obs_t = torch.FloatTensor(obs_batch).to(device)
            global_t = torch.FloatTensor(global_obs).unsqueeze(0).expand(len(agent_names), -1).to(device)

            with torch.no_grad():
                actions, log_probs, values, _ = model.get_action(obs_t, global_t)

            actions_np = actions.cpu().numpy()
            actions_dict = {a: actions_np[i] for i, a in enumerate(agent_names)}

            obs_dict, rewards, terminations, truncations, infos = env.step(actions_dict)

            r = list(rewards.values())[0]
            step_rewards.append(r)
            done = list(terminations.values())[0] or list(truncations.values())[0]

            all_obs.append(obs_batch)
            all_global_obs.append(np.repeat(global_obs.reshape(1, -1), len(agent_names), axis=0))
            all_actions.append(actions_np)
            all_log_probs.append(log_probs.cpu().numpy())
            all_values.append(values.mean().item())  # shared value per step
            all_rewards.append(r)
            all_dones.append(float(done))

            if done or len(env.agents) == 0:
                break

        if len(env.agents) == 0:
            obs_dict, _ = env.reset(seed=seed + ep + 1000)

        # Compute GAE (advantages/returns are per-step scalars)
        advantages, returns = compute_gae(
            all_rewards, all_values, all_dones, gamma, gae_lambda
        )

        # Flatten: each step has n_agents, replicate adv/ret per agent
        obs_flat = np.concatenate(all_obs, axis=0)
        global_flat = np.concatenate(all_global_obs, axis=0)
        actions_flat = np.concatenate(all_actions, axis=0)
        log_probs_flat = np.concatenate(all_log_probs, axis=0)
        adv_flat = np.concatenate([[a] * n_agents for a in advantages], axis=0)
        ret_flat = np.concatenate([[r] * n_agents for r in returns], axis=0)

        if len(adv_flat) == 0:
            continue

        # Normalize advantages
        adv_flat = (adv_flat - adv_flat.mean()) / (adv_flat.std() + 1e-8)

        obs_t = torch.FloatTensor(obs_flat).to(device)
        global_t = torch.FloatTensor(global_flat).to(device)
        actions_t = torch.LongTensor(actions_flat).to(device)
        old_log_probs = torch.FloatTensor(log_probs_flat).to(device)
        adv_t = torch.FloatTensor(adv_flat).to(device)
        ret_t = torch.FloatTensor(ret_flat).to(device)

        # PPO update
        total_loss = 0
        n_batches = (len(obs_flat) + batch_size - 1) // batch_size
        indices = np.random.permutation(len(obs_flat))

        for _ in range(n_epochs):
            for start in range(0, len(obs_flat), batch_size):
                end = min(start + batch_size, len(obs_flat))
                idx = indices[start:end]

                obs_b = obs_t[idx]
                global_b = global_t[idx]
                actions_b = actions_t[idx]
                old_lp_b = old_log_probs[idx]
                adv_b = adv_t[idx]
                ret_b = ret_t[idx]

                log_prob, value, entropy = model.evaluate(obs_b, global_b, actions_b)

                ratio = torch.exp(log_prob - old_lp_b)
                surr1 = ratio * adv_b
                surr2 = torch.clamp(ratio, 1 - clip_eps, 1 + clip_eps) * adv_b
                policy_loss = -torch.min(surr1, surr2).mean()

                value_loss = F.mse_loss(value, ret_b)
                entropy_loss = -entropy.mean()

                loss = policy_loss + value_coef * value_loss + entropy_coef * entropy_loss

                optimizer.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(model.parameters(), 0.5)
                optimizer.step()

                total_loss += loss.item()

        ep_reward = sum(step_rewards)
        ep_score = env.sim._state.get("score", 0)
        episode_rewards.append(ep_reward)
        episode_scores.append(ep_score)

        if (ep + 1) % 10 == 0:
            avg_r = np.mean(episode_rewards[-10:])
            avg_s = np.mean(episode_scores[-10:])
            print(f"Episode {ep+1}/{n_episodes} | Reward: {avg_r:.2f} | Score: {avg_s:.1f} | Loss: {total_loss:.2f}")

        if (ep + 1) % save_every == 0:
            path = f"models/mappo_ep{ep+1}.pt"
            torch.save({"model": model.state_dict(), "optimizer": optimizer.state_dict()}, path)
            print(f"  Saved {path}")

    return model, episode_rewards, episode_scores


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--episodes", type=int, default=5000)
    parser.add_argument("--max-rounds", type=int, default=500)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--map", type=str, default="map_snapshot.json")
    args = parser.parse_args()

    map_path = args.map
    if not os.path.isabs(map_path):
        map_path = os.path.join(os.path.dirname(__file__), map_path)

    train(
        map_path=map_path,
        max_rounds=args.max_rounds,
        n_episodes=args.episodes,
        seed=args.seed,
    )
