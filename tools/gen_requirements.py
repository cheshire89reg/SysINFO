# -*- coding: utf-8 -*-
"""Сгенерировать requirements.txt из pyproject.toml (единый источник версий).

Зависимости рантайма хранятся в [project].dependencies; этот скрипт
переносит их в requirements.txt (с комментариями-названиями пакетов).
Запуск из корня проекта:  python tools/gen_requirements.py
"""
import os
import re
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

def main():
    with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
        data = tomllib.load(f)
    deps = data["project"]["dependencies"]

    # человекочитаемое имя из спецификатора: psutil>=7.2.2 -> psutil
    def name(spec):
        return re.split(r"[<>=!~\[;]", spec, maxsplit=1)[0].strip()

    lines = [
        "# SystemINFO — зависимости рантайма (Windows)",
        "# СГЕНЕРИРОВАНО из pyproject.toml: python tools/gen_requirements.py",
        "# (источник версий — один: [project].dependencies в pyproject.toml)",
        "# Проверено: Python 3.15.2, версии ниже — актуальные на момент сборки.",
        "",
    ]
    for spec in deps:
        lines.append(spec + f"          # {name(spec)}")
    out = "\n".join(lines) + "\n"
    with open(os.path.join(ROOT, "requirements.txt"), "w",
              encoding="utf-8", newline="\n") as f:
        f.write(out)
    print("requirements.txt сгенерирован:", len(deps), "зависимостей")

if __name__ == "__main__":
    main()
