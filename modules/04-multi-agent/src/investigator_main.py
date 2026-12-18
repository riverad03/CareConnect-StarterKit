"""AgentCore Runtime entry point for the evidence investigator (HTTP protocol; code configuration entry_point).
The runtime hosts the bounded loop. Bedrock does the inference. The request is a task ID and nothing else; see
investigation/runtime_app.py. Not deployed by anything yet: infrastructure for it is written as a plan only.
"""
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from investigation import runtime_app
app = BedrockAgentCoreApp()
_deps = None
@app.entrypoint
def invoke(payload, context=None):
    global _deps
    if _deps is None:          # built on first use, so importing this file needs no AWS settings
        _deps = runtime_app.deps_from_env()
    return runtime_app.investigate(payload, _deps)
if __name__ == "__main__":
    app.run()
