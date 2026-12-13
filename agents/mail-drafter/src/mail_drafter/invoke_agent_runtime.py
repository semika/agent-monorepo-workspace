
import boto3
from mail_drafter.config import settings
import uuid
import json
from botocore.exceptions import ClientError, ParamValidationError

# Invoke the agent runtime as a specific user. 
# This is useful for multi-user scenarios where you want to maintain separate sessions or contexts for each user.
def invoke_as_user(prompt: str, user_id: str, session_id: str | None = None):
    # A UUID is 36 characters, satisfying the AgentCore session ID requirement.
    runtime_session_id = session_id or str(uuid.uuid4())

    agent_core_client = boto3.client(
        "bedrock-agentcore",
        region_name=settings.aws_region,
    )

    # This structure must exactly match what your agent entry point expects.
    request_payload = {
        "input": {
            "prompt": prompt,
            "user_id": user_id,
            "session_id": runtime_session_id,
        }
    }

    # AgentCore expects bytes/file-like data, not a plain Python string.
    payload_bytes = json.dumps(request_payload).encode("utf-8")

    try:
        print("Agent ARN:", settings.agent_arn)
        print("Region:", settings.aws_region)
        print("Runtime session ID:", runtime_session_id)
        print("Payload:", json.dumps(request_payload, indent=2))

        response = agent_core_client.invoke_agent_runtime(
            agentRuntimeArn=settings.agent_arn,
            runtimeSessionId=runtime_session_id,
            qualifier="DEFAULT",
            contentType="application/json",
            accept="application/json",
            payload=payload_bytes,
        )

        response_body = response["response"].read()
        response_text = response_body.decode("utf-8")

        print("Status code:", response.get("statusCode"))
        print("Content type:", response.get("contentType"))
        print("Raw response:", response_text)

        if not response_text:
            return None

        return json.loads(response_text)

    except ParamValidationError as exc:
        print("Invalid Boto3 request parameters:", str(exc))
        raise

    except ClientError as exc:
        error_response = exc.response

        print(
            "AgentCore ClientError:",
            json.dumps(error_response, indent=2, default=str),
        )

        raise

    except Exception as exc:
        print(
            f"Unexpected AgentCore invocation error: "
            f"{type(exc).__name__}: {exc}"
        )
        raise



def invoke_as_user_(user_id, session_id, prompt):
    try:
        agent_core_client = boto3.client('bedrock-agentcore', region_name=settings.aws_region)
        payload = json.dumps({
            "input": {
                "prompt": prompt,
                "user_id": user_id,
                "session_id": session_id
                }
        })

        response = agent_core_client.invoke_agent_runtime( 
            agentRuntimeArn=settings.agent_arn,
            runtimeSessionId = session_id,  # Must be 33+ chars
            payload = payload,
            qualifier="DEFAULT"
        )

        # For detail list of all the supported parameters for invoke_agent_runtime, refer to:
        # https://docs.aws.amazon.com/bedrock-agentcore/latest/APIReference/API_InvokeAgentRuntime.html

        response_body = response['response'].read()
        response_data = json.loads(response_body)
        print("Agent Response:", response_data)
        return response_data
        
    except Exception as e:
        print(f"Error invoking Agent Runtime: {str(e)}")
        raise e