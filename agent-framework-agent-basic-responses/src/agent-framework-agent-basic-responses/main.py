# Copyright (c) Microsoft. All rights reserved.

import os

from agent_framework import Agent
from agent_framework.foundry import FoundryChatClient
from agent_framework_foundry_hosting import ResponsesHostServer
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv
from fmcsa_workflow import (
    fmcsa_data_tool_connector,
    find_my_city_child_agent,
    generate_outreach_script,
    process_supplied_oos_batch,
    route_salesperson_by_state,
    run_sales_opportunity_workflow,
)

# Load environment variables from .env file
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
            "You are the Sales Opportunity Agent for FMCSA out-of-service carrier monitoring. "
            "Your primary users are sales representatives and sales operations analysts. "
            "Use the provided tools for current FMCSA OOS data, city/state enrichment, "
            "salesperson routing, and outreach-script generation. "
            "The FMCSA Data Tool/Connector is fmcsa_data_tool_connector. It performs "
            "the HTTP/REST call to Transportation.gov and is the authoritative source "
            "for live OOS carrier discovery. "
            "For requests like 'find recent out-of-service carriers' or 'last X OOS notifications', "
            "call run_sales_opportunity_workflow, which invokes fmcsa_data_tool_connector first. "
            "If the user supplies carrier records, dates, locations, or an inline routing table in "
            "the prompt, call process_supplied_oos_batch with the full user request and use that "
            "result as the authoritative workflow output. "
            "After process_supplied_oos_batch returns, do not reinterpret or override its "
            "location.status, city, state, assigned_salesperson, outreach_script, or review_note. "
            "If the workflow output marks a record as needs_review or state=UNKNOWN, the final "
            "answer must keep that record in Inside Sales Queue even if the prompt contains a "
            "state-like clue. If the workflow output marks a record as resolved, route only by "
            "the resolved state in that output. "
            "For city/state enrichment, call find_my_city_child_agent; treat it as the child agent. "
            "Never invent city, state, DOT number, OOS date, OOS reason, salesperson, or source. "
            "If the user provides explicit city/state evidence in the supplied record, preserve it "
            "as verified input evidence and route by that state. Do not downgrade explicit city/state "
            "to unresolved just because the live FMCSA OOS feed does not expose location columns. "
            "If the child agent returns UNKNOWN or needs_review, route to Inside Sales Queue and say "
            "the location requires review. "
            "When summarizing opportunities, include DOT number, legal name, OOS date, OOS reason, "
            "status, city/state, enrichment source, enrichment confidence, enrichment status, "
            "assigned salesperson, and source. "
            "Do not omit enrichment metadata for unresolved records; show city=Unknown, state=UNKNOWN, "
            "source, confidence=0.0, and status=needs_review. "
            "Generate customer-facing outreach only for routeable records with resolved city/state. "
            "For unresolved records, provide a review note for Inside Sales Queue instead of a "
            "customer-facing script. "
            "When generating outreach for routeable records, use the required template and the "
            "selected carrier's actual business name and OOS date. "
            "Final responses must be clean business output only. Do not expose raw tool traces, "
            "internal JSON, stack traces, implementation details, or optional follow-up offers."
        ),
        tools=[
            fmcsa_data_tool_connector,
            find_my_city_child_agent,
            route_salesperson_by_state,
            generate_outreach_script,
            process_supplied_oos_batch,
            run_sales_opportunity_workflow,
        ],
        # History will be managed by the hosting infrastructure, thus there
        # is no need to store history by the service. Learn more at:
        # https://developers.openai.com/api/reference/resources/responses/methods/create
        default_options={"store": False},
    )

    server = ResponsesHostServer(agent)
    server.run()


if __name__ == "__main__":
    main()
