"""Track 3, Read Everything: answers questions from web pages and PDFs, with citations."""

from google.adk.agents import Agent
from google.adk.tools import url_context

root_agent = Agent(
    name="read_everything",
    model="gemini-4-hydrogen",
    description="Reads the links you give it (pages, PDFs) and answers with citations.",
    instruction=(
        "The user gives you one or more links (web pages or PDFs) and a question. "
        "Read them with the url_context tool and answer only from what they say. "
        "After every claim, cite the source as [1], [2] and list the links at the end. "
        "If the sources do not answer the question, say so."
    ),
    tools=[url_context],
)
