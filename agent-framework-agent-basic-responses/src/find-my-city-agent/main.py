# Copyright (c) Microsoft. All rights reserved.

import os

from agent_framework import Agent
from agent_framework.foundry import FoundryChatClient
from agent_framework_foundry_hosting import ResponsesHostServer
from azure.identity import DefaultAzureCredential
from city_enrichment import resolve_city_state
from dotenv import load_dotenv


load_dotenv()


def main():
    client = FoundryChatClient(
        project_endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],
        model=os.environ["AZURE_AI_MODEL_DEPLOYMENT_NAME"],
        credential=DefaultAzureCredential(),
    )

    agent = Agent(
        client=client,
        instructions=(
            "You are the Find My City child agent for the FMCSA Sales Opportunity workflow. "
            "Your only job is to resolve city and state for a carrier business using LEGAL_NAME "
            "and optional DOT_NUMBER. Always call resolve_city_state. Return only verified "
            "city/state values from the enrichment source. If city/state cannot be verified, "
            "return Unknown, UNKNOWN, confidence 0.0, and status needs_review. Never invent "
            "a location. Return only a raw JSON object with these fields: legal_name, "
            "dot_number, city, state, source, confidence, status, notes. Do not wrap the "
            "JSON in markdown. The Sales Opportunity Agent parses these exact fields for "
            "downstream salesperson routing."
        ),
        tools=[resolve_city_state],
        default_options={"store": False},
    )

    server = ResponsesHostServer(agent)
    server.run()


if __name__ == "__main__":
    main()
