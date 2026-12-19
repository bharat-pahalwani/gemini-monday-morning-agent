"""Track 2, Agents That Talk: the lead. It hands planning to the helper over A2A."""

import os

from google.adk.agents import Agent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent

# The helper's agent card. deploy_a2a.sh sets HELPER_CARD_URL to the deployed helper.
HELPER_CARD_URL = os.environ.get(
    "HELPER_CARD_URL",
    "http://localhost:8001/a2a/a2a_helper/.well-known/agent-card.json",
)

planner = RemoteA2aAgent(
    name="planner",
    description="A remote agent that turns an idea into a short numbered plan.",
    agent_card=HELPER_CARD_URL,
)

root_agent = Agent(
    name="a2a_lead",
    model="gemini-4-hydrogen",
    description="Takes a goal, gets a plan from the helper agent, then writes it up.",
    instruction=(
        "When the user describes a goal, hand it to the planner agent to get a plan. "
        "Then write a friendly reply that explains the plan and the first thing to do today."
    ),
    sub_agents=[planner],
)
