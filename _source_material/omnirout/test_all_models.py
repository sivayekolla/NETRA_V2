from openai import OpenAI
import time

BASE_URL = "http://localhost:20128/v1"

client = OpenAI(
    base_url=BASE_URL,
    api_key="dummy"
)

print("=" * 80)
print("Fetching models from Omniroute...")
print("=" * 80)

try:
    models = client.models.list().data
except Exception as e:
    print("Failed to fetch models")
    print(e)
    exit()

print(f"\nFound {len(models)} models.\n")

working = []
failed = []

for i, model in enumerate(models, start=1):

    model_name = model.id

    print("-" * 80)
    print(f"[{i}/{len(models)}] Testing: {model_name}")

    try:
        start = time.time()

        response = client.chat.completions.create(
            model=model_name,
            messages=[
                {
                    "role": "user",
                    "content": "Reply with exactly: OK"
                }
            ],
            max_tokens=10,
            timeout=30
        )

        elapsed = time.time() - start

        answer = response.choices[0].message.content.strip()

        print(f"✅ WORKING ({elapsed:.2f}s)")
        print(f"Response: {answer}")

        working.append((model_name, elapsed))

    except Exception as e:

        print("❌ FAILED")
        print(str(e))

        failed.append((model_name, str(e)))

print("\n")
print("=" * 80)
print("SUMMARY")
print("=" * 80)

print(f"\nWorking Models : {len(working)}")
print(f"Failed Models  : {len(failed)}")

print("\nWORKING")
print("-" * 80)

for model, t in sorted(working, key=lambda x: x[1]):
    print(f"{model:<40} {t:.2f}s")

print("\nFAILED")
print("-" * 80)

for model, err in failed:
    print(model)
    print(err)
    print()

with open("working_models.txt", "w", encoding="utf-8") as f:
    for model, t in working:
        f.write(f"{model},{t:.2f}\n")

with open("failed_models.txt", "w", encoding="utf-8") as f:
    for model, err in failed:
        f.write(f"{model}\n{err}\n\n")

print("\nResults saved to:")
print("working_models.txt")
print("failed_models.txt")