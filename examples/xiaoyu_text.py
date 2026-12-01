"""Call the partner text API with either official Python SDK."""

import argparse
import os
from typing import Iterable


def print_stream(pieces: Iterable[str]) -> None:
    for piece in pieces:
        print(piece, end="", flush=True)
    print()


def openai_text(root: str, key: str, mode: str, prompt: str, stream: bool) -> None:
    from openai import OpenAI

    with OpenAI(base_url=f"{root}/v1", api_key=key, max_retries=0) as client:
        if mode == "chat":
            messages = [{"role": "user", "content": prompt}]
            if stream:
                with client.chat.completions.create(
                    model="xiaoyu", messages=messages, stream=True,
                ) as result:
                    finish_reason = None
                    for chunk in result:
                        for choice in chunk.choices:
                            if choice.delta.content:
                                print(choice.delta.content, end="", flush=True)
                            finish_reason = choice.finish_reason or finish_reason
                    print()
                    if finish_reason != "stop":
                        raise SystemExit(f"Chat stream ended with finish_reason={finish_reason}.")
            else:
                result = client.chat.completions.create(model="xiaoyu", messages=messages)
                print(result.choices[0].message.content)
            return

        params = {"model": "xiaoyu", "input": prompt, "store": False}
        if stream:
            with client.responses.stream(**params) as result:
                print_stream(event.delta for event in result if event.type == "response.output_text.delta")
                final = result.get_final_response()
                if final.status != "completed":
                    raise SystemExit(f"Responses request ended with status {final.status}.")
        else:
            print(client.responses.create(**params).output_text)


def anthropic_text(root: str, key: str, prompt: str, stream: bool) -> None:
    from anthropic import Anthropic

    with Anthropic(base_url=root, api_key=key, max_retries=0) as client:
        params = {
            "model": "xiaoyu",
            "max_tokens": 512,
            "messages": [{"role": "user", "content": prompt}],
        }
        if stream:
            with client.messages.stream(**params) as result:
                print_stream(result.text_stream)
                final = result.get_final_message()
                if final.stop_reason != "end_turn":
                    raise SystemExit(f"Messages stream ended with stop_reason={final.stop_reason}.")
        else:
            result = client.messages.create(**params)
            print("".join(block.text for block in result.content if block.type == "text"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["responses", "chat", "anthropic"])
    parser.add_argument("prompt")
    parser.add_argument("--stream", action="store_true")
    args = parser.parse_args()
    key = os.environ["XIAOYU_API_KEY"]
    root = os.environ.get("XIAOYU_API_ROOT", "https://open.ichinese.cn/xiaoyu").rstrip("/")
    if args.mode == "anthropic":
        anthropic_text(root, key, args.prompt, args.stream)
    else:
        openai_text(root, key, args.mode, args.prompt, args.stream)


if __name__ == "__main__":
    main()
