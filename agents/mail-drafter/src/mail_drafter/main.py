import os
import sys
import logging
from typing import Dict, Any
from datetime import datetime
import boto3
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import interrupt, Command
from langgraph.config import get_store
from langchain_core.messages import BaseMessage, AnyMessage, SystemMessage, HumanMessage, AIMessage
from mail_drafter.config import settings
from langchain_aws import ChatBedrockConverse
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from strands import Agent
from agent_shared.dynamodb_store import DynamoDBStore
from agent_shared.dynamodb_aws_store import DynamoDBAWSStore
import uuid
from mail_drafter.state import AgentState
from fastapi.middleware.cors import CORSMiddleware
from mail_drafter.output import ClarifierDecision, ReviewDecision, DraftOutput
from mail_drafter.invoke_agent_runtime import invoke_as_user

LOG_DIR = "logs"
MAX_CLARIFICATION_ROUNDS = 5

class InvocationRequest(BaseModel):
    input: Dict[str, Any]

class InvocationResponse(BaseModel):
    output: Dict[str, Any]

app = FastAPI(title="Mail Drafter", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)

os.makedirs(LOG_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s- %(levelname)s - %(message)s",
    handlers=[
        #logging.FileHandler(os.path.join(LOG_DIR, "execution.log"), mode="w"),
        logging.StreamHandler(sys.stdout),
    ],
    )

logger = logging.getLogger(__name__)

def write_text_file(filename:str, content:str):
    filepath = os.path.join(LOG_DIR, filename)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

def format_conversation(messages):
    lines = []
    for m in messages:
        role = getattr(m, "type", "user")
        content = getattr(m, "content", str(m))
        lines.append(f"{role}: {content}")
    
    formatted_message = "\n".join(lines)
    #Loggin the message for learning purpose
    logger.info(f"Conversation History: {formatted_message}")    
    return formatted_message

model = ChatBedrockConverse(
        # claude sonet will have to be used via inference profile.
        model_id=settings.model_id,  # cross-region inference profile
        region_name=settings.aws_region,
        temperature=1,
        provider='anthropic'
        #guardrail_config=GUARDRAIL_CONFIG
    )


gatherer_model_structured = model.with_structured_output(ClarifierDecision)
reviewer_model_structured = model.with_structured_output(ReviewDecision)
drafter_model_structured = model.with_structured_output(DraftOutput)


## Gatherer agent ###
## Checks whether the conversation so far has enough concrete detail to produce final
## content with no placeholders. If not, it asks the user a question and the graph pauses.
## The pending question is cached in state so a resume never re-runs the LLM call -
## interrupt() replays this node from the top, and skipping straight to interrupt()
## when a question is already pending avoids a wasted duplicate call.

def gatherer_agent(state: AgentState) -> AgentState:
    logger.info("Gatherer agent started..!")
    question = state.get("pending_question", "")

    if not question:
        system_msg = SystemMessage(f"""
            You are a details-gathering agent to make email draft in a multi agent AI system.
         
            You need to gather necessary details from the end user before drafing the final email.

            The following informations are mandatory before making the emai draft.
            1. Recipient name.
            2. The purpose of the email.
            3. Informations like date, time where relevent to user requirement.
            4. The name must appear in the signature.
               ex: Best Regards
                   Jake Thomsan
            
            You need to adhear to the following rules,

            1. Do not ask any sensitive informations like Credit Card numbers, bank account numbers etc. 
            2. Do not ask any PII except Name for the signature.
            3. Do not make the content lengthy. 
            4. Do not try to perform any attachments.      

            Look at the conversation so far and decide whether there is enough concrete
            information to produce the user's requested content with no placeholders left
            to fill in (e.g. no [Your Name], [Date], etc).

            Conversation so far:
            {format_conversation(state.get('messages', []))}

            Do not
        """)

        decision = gatherer_model_structured.invoke([system_msg])
        logger.info(f"Gatherer decision: {decision}")
        state["clarification_rounds"] = state.get("clarification_rounds", 0) + 1

        if decision.ready or state["clarification_rounds"] >= MAX_CLARIFICATION_ROUNDS:
            state["ready"] = True
            state["pending_question"] = ""
            return state

        question = decision.question

        '''
            When you call interrupt, here’s what happens:
            (1) Graph execution gets suspended at the exact point where interrupt is called.
            (2) State is saved using the checkpointer so execution can be resumed later, 
                In production, this should be a persistent checkpointer (e.g. backed by a database)
            (3) Value ({"question": question}) is returned to the caller under __interrupt__ with the default invoke() API; 
                it can be any JSON-serializable value (string, object, array, etc.)
            (4) Graph waits indefinitely until you resume execution with a response.
            (5) Graph will resume with 'resume' command.
                agent.invoke(Command(resume=user_query), config=config)
            (6) The response of the user is passed back into the node when you resume, 
                becoming the return value of the interrupt() call
        '''

    answer = interrupt({"question": question})
    state["messages"] = [AIMessage(question), HumanMessage(answer)]
    state["pending_question"] = ""
    state["ready"] = False
    return state

def gatherer_router(state: AgentState) -> str:
    return "drafter_agent" if state.get("ready") else "gatherer_agent"

# This is the drafter agent who plans and writes the final content in one pass
def get_past_email_draft(state: AgentState):
    namespace = ("emails", state['merchant_id'], state['user_id'])
    past_drafts = get_store().search(namespace, limit=5)
    past_drafts_text = "\n\n".join(
            f"- {item.value.get('content', '')}" for item in past_drafts
        ) or "No past drafts on file for this user."
    return past_drafts_text

def get_past_email_draft_(state: AgentState):
    past_drafts = get_store().search((state['user_id'], "emails"), limit=5)
    past_drafts_text = "\n\n".join(
            f"- {item.value.get('content', '')}" for item in past_drafts
        ) or "No past drafts on file for this user."
    return past_drafts_text

def drafter_agent(state : AgentState) -> AgentState:

    state['draft_calls'] += 1
    logger.info(f"Drafter call # {state['draft_calls']}")

    # past_drafts = get_store().search((state['user_id'], "emails"), limit=5)
    # past_drafts_text = "\n\n".join(
    #     f"- {item.value.get('content', '')}" for item in past_drafts
    # ) or "No past drafts on file for this user."

    past_drafts_text = get_past_email_draft(state)
    
    system_msg = SystemMessage(f"""

        You are a drafting agent in a multi agent AI system.

        Conversation with the user (contains all the concrete details you need):
        {format_conversation(state.get('messages', []))}

        Previous reviewer feedback : {state['review_reason']}

        This user's past drafted emails, for tone and style reference only - do not
        copy factual details (names, dates, etc.) from them into the new draft unless
        the user repeated those details in the current conversation:
        {past_drafts_text}

        Write the best possible final, ready-to-send content using the concrete details
        from the conversation. Never use placeholders like [Your Name] - use the actual
        values the user provided. If reviewer feedback exists, explicitly fix those.

    """)

    response = drafter_model_structured.invoke([system_msg])
    state['draft_response'] = response.content
    state['email_category'] = response.email_category

    write_text_file(f"draft_output_{state['draft_calls']}.txt", response.content)
    logger.info(f"Drafter output {[state['draft_calls']]} : {response.content}")
    return state

# This is the reviewer agent
# Review can be done by using a different model.
def reviewer_agent(state: AgentState) -> AgentState:
    state['reviewer_calls'] += 1
    logger.info(f"Reviewer call # {state['reviewer_calls']}")

    system_msg = SystemMessage(f"""

        You are a strict reviewer agent.

        Conversation : {format_conversation(state.get('messages', []))}

        Draft response : {state['draft_response']}

        Check for:
        - the content is rich enough for the specified field
        - clarity and simplicity
        - lenth of the email. lenthy emails are hard to read. short and summarize the content so that the read can grab the intention quickly.
        - necessary details are included.
        - actionable recommendations
        - no leftover placeholders (e.g. [Your Name], [Date])

        Decide whether to approve the draft as-is, or ask for a revision, and always
        give a reason for your decision.
    """)

    decision = reviewer_model_structured.invoke([system_msg])
    logger.info(f"Reviewer decision: {decision}")

    state['review_decision'] = decision.decision
    state['review_reason'] = decision.reason

    write_text_file(f"reviewer_output_{state['reviewer_calls']}.txt",
                    f"Decision: {decision.decision}\nReason: {decision.reason}")
    logger.info(f"Reviewer result - Reviewer Calls: {state['reviewer_calls']} Decision: {decision.decision}, Reason: {decision.reason}")

    return state

def review_router(state) -> str:
    if state['review_decision'] == "approve" or state['reviewer_calls'] >= 2:
        return "__end__"

    state['revision_count'] = state['revision_count'] + 1
    return "drafter_agent"

#Define the Agent workflow
agent_builder = StateGraph(AgentState)

agent_builder.add_node("gatherer_agent", gatherer_agent)
agent_builder.add_node("drafter_agent", drafter_agent)
agent_builder.add_node("reviewer_agent", reviewer_agent)

agent_builder.set_entry_point("gatherer_agent")
agent_builder.add_conditional_edges(
    "gatherer_agent",
    gatherer_router,
    {
        "drafter_agent": "drafter_agent",
        "gatherer_agent": "gatherer_agent",
    }
)
agent_builder.add_edge("drafter_agent", "reviewer_agent")
agent_builder.add_conditional_edges(
    "reviewer_agent",
    review_router,
    {
        "drafter_agent": "drafter_agent",
        "__end__":END
    }
)

# Compile the workflow
# Use a durable checkpointer in production - backed by a database
checkpointer = InMemorySaver()
_store = DynamoDBStore(table_name=settings.email_history_table, region_name=settings.aws_region)

## Learning purpose - AWS DynamoDBStore
memory = DynamoDBAWSStore(
    table_name="email-drafts-memory",
    aws_region=settings.aws_region,
    embedding_model_id=settings.embedding_model_id,
    dims=1536
)
store = memory.store

agent = agent_builder.compile(checkpointer=checkpointer, store=store)

# Show the agent
# Written to the agent root (agents/mail-drafter/), not inside the package
graph_path = os.path.join(os.path.dirname(__file__), "..", "..", "multi-agent-workflow..png")
with open(graph_path, "wb") as f:
    f.write(agent.get_graph(xray=True).draw_mermaid_png())

bedrock_rt = boto3.client("bedrock-runtime", region_name=settings.aws_region)

def guardrail_block_message(text: str, source: str) -> str | None:
    """Returns the guardrail's blocked message if it intervened, else None."""
    resp = bedrock_rt.apply_guardrail(
        guardrailIdentifier=settings.guardrail_id,
        guardrailVersion=settings.guardrail_version,
        source=source,                      # "INPUT" or "OUTPUT"
        content=[{"text": {"text": text}}],
    )
    logger.info(f"Guardrail Intervened : {resp}")
    if resp["action"] == "GUARDRAIL_INTERVENED":
        outputs = resp.get("outputs") or [{"text": "This request can't be processed."}]
        return outputs[0]["text"]          # your blockedInputMessaging / blockedOutputsMessaging
    return None

@app.post("/invocations", response_model=InvocationResponse)
async def invoke_agent(request: InvocationRequest):
    try:
        logger.info(
            "Agent invocation started session_id=%s",
            request.input,
        )
        user_query = request.input.get("prompt", "")
        user_id = request.input.get("user_id", "")
        session_id = request.input.get("session_id", "")
        merchant_id = request.input.get("merchant_id", "")

        if not user_query:
            raise HTTPException(
                status_code=400,
                detail="No prompt found in input. Please provide a 'prompt' key in the input."
            )
        if not session_id:
            raise HTTPException(
                status_code=400,
                detail="No session_id found in input. Please provide a 'session_id' key so the conversation can be resumed across turns."
            )
        if not user_id:
            raise HTTPException(
                status_code=400,
                detail="No user_id found in input. Please provide a 'user_id' key so drafted emails can be saved to that user's history."
            )
        if not merchant_id:
            raise HTTPException(
                status_code= 400,
                detail="No merchant_id found in input. Please provide a 'merchant_id' in input data"
            )
        
        #Apply guardrails
        if (msg := guardrail_block_message(user_query, "INPUT")):
            return InvocationResponse(output={"status": "blocked", "message": msg,
                                            "session_id": session_id,
                                            "timestamp": datetime.utcnow().isoformat()})

        thread_id = f"{user_id}:{session_id}"
        config = {"configurable": {"thread_id": thread_id}}

        existing_state = agent.get_state(config)
        is_resuming = bool(existing_state.next)

        if is_resuming:
            result = agent.invoke(Command(resume=user_query), config=config)
        else:
            initial_state = {
                "merchant_id": merchant_id,
                "messages": [HumanMessage(user_query)],
                "user_id": user_id,
                "user_query": user_query,
                "draft_response": "",
                "draft_calls": 0,
                "reviewer_calls": 0,
                "review_decision": "",
                "review_reason": "",
                "revision_count": 0,
                "ready": False,
                "pending_question": "",
                "clarification_rounds": 0,
                "email_category":""
            }
            ## When invoking the agent/graph, the result is current state of the graph.
            result = agent.invoke(initial_state, config=config)

        if result.get("__interrupt__"):
            question = result["__interrupt__"][0].value["question"]
            write_text_file("final_output.txt", f"Clarifying question: {question}")
            logger.info(f"Clarifying question asked: {question}")
            response_payload = {
                "status": "needs_input",
                "message": question,
                "session_id": session_id,
                "timestamp": datetime.utcnow().isoformat(),
            }
            return InvocationResponse(output=response_payload)

        final_output = f"""
                User query : {result['user_query']}\n
                Draft Response : {result['draft_response']}\n
                Draft calls: {result['draft_calls']}\n
                Reviewer calls: {result['reviewer_calls']}\n
                Review decision: {result['review_decision']}\n
                Revision count: {result['revision_count']}\n
                """
        ## Apply guardrails for final draft response
        if (msg := guardrail_block_message(result["draft_response"], "OUTPUT")):
            return InvocationResponse(output={
                                                "status": "blocked", 
                                                "message": msg,
                                                "session_id": session_id,
                                                "timestamp": datetime.utcnow().isoformat()
                                                })
        
        write_text_file("final_output.txt", final_output)
        logger.info(final_output)
        print(final_output)

        ## save data into the store
        created_at = datetime.utcnow().isoformat()
        memory_id = str(uuid)
        '''
        Putting an entry into persistence store
            #store.put(<namespace>, <memory_id>, <content>)
        
        Memories are namespaced by a tuple, which is (<user_id>, "memories") in the following example. 
        The namespace can be any length and represent anything, does not have to be user specific.    
        ex: 
            user_id = "semika"
            namespace_for_memory = (user_id, "emails")

            namespace_for_categories = (user_id, "email_category") // personal, office etc

        User random unique UUID for "memory_id"

        The content is a a dictionary object.    
        '''

        namespace = ("emails", merchant_id, user_id)
        store.put(namespace, str(uuid.uuid4()), {
            "user_id": user_id,
            "session_id": session_id,
            "request_summary": result['user_query'],
            "content": result['draft_response'],
            "email_category":result['email_category']
        })

        # store.put((user_id, "emails"), created_at, {
        #     "user_id": user_id,
        #     "session_id": session_id,
        #     "request_summary": result['user_query'],
        #     "content": result['draft_response'],
        #     "email_category":result['email_category']
        # })

        response_payload = {
            "status": "completed",
            "message": result['draft_response'],
            "session_id": session_id,
            "timestamp": created_at,
        }

        return InvocationResponse(output=response_payload)

    except HTTPException as e:
        logger.exception(
            "Agent invocation failed session_id=%s",
            e,
        )
        logger.error("Agent processing failed: %s", "major problem", exc_info=True)
        raise
    except Exception as e:
        logger.error("Agent processing failed: %s", "major problem", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Agent processing failed: {str(e)}")

@app.get("/emails/{user_id}")
async def get_email_history(user_id: str):
    items = store.search((user_id, "emails"), limit=100)
    return {"user_id": user_id, "emails": [item.dict() for item in items]}

# This API end point for local testing only.
@app.post("/invoke-agent-as-user", response_model=InvocationResponse)        
async def invoke_agent_as_user(request: InvocationRequest) -> InvocationResponse:
    try:
        prompt = request.input.get("prompt", "")
        session_id = request.input.get("session_id")
        user_id = request.input.get("user_id")

        if (prompt is None or session_id is None or user_id is None):
            raise HTTPException(
                status_code=400, 
                detail="Missing required fields. Please provide 'prompt', 'session_id', and 'user_id' in the input."
            )
        response_data = invoke_as_user(prompt, user_id, session_id)

        return InvocationResponse(output=response_data)

    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Agent API invocation failed: {str(e)}")
    
@app.get("/ping")
async def ping():
    return {"status": "healthy"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)
