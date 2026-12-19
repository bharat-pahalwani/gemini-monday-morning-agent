"""Track 2, Agents That Talk: the helper. Other agents call it over A2A."""

from google.adk.agents import Agent

root_agent = Agent(
    name="a2a_helper",
    model="gemini-4-hydrogen",
    description="Turns a rough idea into a short, structured plan.",
    instruction=(
        "You receive a task from another agent. Reply with a numbered plan of at most "
        "five steps, each one line, and nothing else."
    ),
)
