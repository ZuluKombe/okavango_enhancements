import hashlib
import json
from pathlib import Path

import frappe


def section(script):
    start = script.index("// 7. FETCH JOURNAL ENTRY VALUES")
    end = script.index("\n                    },\n", start)
    return script[start:end]


def execute():
    name = "Okavango OPR Original Package Clone"
    if not frappe.db.exists("Client Script", name):
        return
    doc = frappe.get_doc("Client Script", name)
    current = doc.script.replace("\r\n", "\n")
    packaged = json.loads(Path(__file__).with_name("client_script_seed.json").read_text())
    replacement = section(packaged[0]["script"].replace("\r\n", "\n"))
    block = section(current)
    if block == replacement:
        return
    if hashlib.sha256(block.encode()).hexdigest() != "94ceb1d7f4df3acef266a8f6285042a4186c78d183b3216c2fb4a85ef265acc3":
        frappe.throw("The OPR Finance button has local changes. Review the Client Script before upgrading.")
    doc.script = current.replace(block, replacement, 1)
    doc.save()
