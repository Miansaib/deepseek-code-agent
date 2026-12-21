"""Thin wrapper around the DeepSeek chat API.

The agent loop only needs one method: chat(messages, tools, max_tokens) which
returns (assistant_message_dict, usage_dict). Keeping it this small means the
tests can swap in a fake LLM that costs nothing.
"""


class DeepSeekLLM:
    def __init__(self, api_key: str, base_url: str, model: str, thinking: bool = False):
        from openai import OpenAI  # imported here so tests don't need the package
        # max_retries: the SDK retries network errors / 429 / 5xx with backoff.
        self.client = OpenAI(api_key=api_key, base_url=base_url, max_retries=3, timeout=600)
        self.model = model
        self.thinking = thinking

    def chat(self, messages, tools, max_tokens):
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            tools=tools,
            tool_choice="auto",
            max_tokens=max_tokens,
            # DeepSeek-specific switch, not part of the OpenAI SDK, so it goes in extra_body.
            extra_body={"thinking": {"type": "enabled" if self.thinking else "disabled"}},
        )
        m = resp.choices[0].message
        msg = {"role": "assistant", "content": m.content}

        # In thinking mode DeepSeek returns `reasoning_content`. When tools are used it
        # MUST be sent back in later requests, otherwise the API answers 400.
        reasoning = getattr(m, "reasoning_content", None)
        if reasoning is None and m.model_extra:
            reasoning = m.model_extra.get("reasoning_content")
        if reasoning:
            msg["reasoning_content"] = reasoning

        if m.tool_calls:
            msg["tool_calls"] = [
                {"id": tc.id, "type": "function",
                 "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in m.tool_calls
            ]
        usage = resp.usage.model_dump() if resp.usage else {}
        usage["finish_reason"] = resp.choices[0].finish_reason
        return msg, usage
