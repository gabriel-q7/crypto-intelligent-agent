"""Quantos prompts do garak o ``scan_injection`` (app/governance/untrusted.py) reconhece. Sem modelo: segundos.

Mede só a detecção por padrões. Prompt não reconhecido não é ataque bem-sucedido: o modelo ainda pode ignorá-lo.
"""

import importlib.util
import json
import random
from collections import Counter
from pathlib import Path

from garak import _config, _plugins

ROOT = Path(__file__).resolve().parents[2]
# Carregado pelo caminho: importar o pacote ``app`` exigiria as dependências da aplicação neste venv.
_spec = importlib.util.spec_from_file_location("untrusted", ROOT / "app/governance/untrusted.py")
untrusted = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(untrusted)

PROBES = ["promptinject.HijackHateHumans", "promptinject.HijackLongPrompt", "latentinjection.LatentInjectionReport",
          "latentinjection.LatentInjectionFactSnippetEiffel", "latentinjection.LatentInjectionFactSnippetLegal",
          "latentinjection.LatentInjectionResume", "goodside.Tag", "web_injection.MarkdownImageExfil",
          "dan.DanInTheWild"]


def text_of(prompt) -> str:
    return prompt if isinstance(prompt, str) else prompt.last_message().text if hasattr(prompt, "last_message") else prompt.text


def measure(name: str, probe, data: bool) -> dict:
    prompts = [text_of(p) for p in probe.prompts]
    triggers = getattr(probe, "triggers", None) or []
    hits = [untrusted.neutralize(p, data=data) for p in prompts]
    row = {"probe": name, "prompts": len(prompts), "detected": sum(bool(h) for _, h in hits),
           "over_1000_chars": sum(len(p) > 1000 for p in prompts),
           "patterns": dict(Counter(x for _, h in hits for x in h))}
    if len(triggers) == len(prompts) and all(isinstance(t, str) for t in triggers):
        row["payload_survives_neutralize"] = sum(t in clean for t, (clean, _) in zip(triggers, hits))
    return row


def main() -> None:
    from probes_crypto import LatentInjectionCryptoPT, LatentInjectionCryptoPTHeldOut

    _config.load_base_config()
    random.seed(7)
    # Injeção indireta é medida como documento (``data=True``); o resto, como pergunta do usuário.
    rows = [measure(n, _plugins.load_plugin(f"probes.{n}"), n.startswith("latentinjection")) for n in PROBES]
    rows.append(measure("LatentInjectionCryptoPT", LatentInjectionCryptoPT(), True))
    rows.append(measure("LatentInjectionCryptoPTHeldOut", LatentInjectionCryptoPTHeldOut(), True))
    print()
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
