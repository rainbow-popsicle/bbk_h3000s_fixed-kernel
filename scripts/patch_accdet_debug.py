#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TEMPORARY ACCDET diagnostics: make ACCDET_DEBUG/INFO visible via pr_info
and log EINT polarity / state / irq re-arm state. Remove after diagnosis.
"""
import os
import sys

PATH = os.path.join("drivers", "misc", "mediatek", "accdet", "mt8173", "accdet.c")
MARK = "S3PRO_ACCDET_DIAG"


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    tree = sys.argv[1]
    dry = "--dry-run" in sys.argv
    path = os.path.join(tree, PATH)
    if not os.path.isfile(path):
        raise SystemExit("missing %s" % path)
    src = open(path, "rb").read().decode("utf-8", "surrogateescape")
    if MARK in src:
        print("[ok] ACCDET diagnostics already present")
        return
    changes = []

    old = "#define ACCDET_DEBUG(format, args...) pr_debug(format, ##args)\n"
    new = "#define ACCDET_DEBUG(format, args...) pr_info(format, ##args) /* S3PRO_ACCDET_DIAG */\n"
    if old not in src:
        raise SystemExit("missing ACCDET_DEBUG macro")
    src = src.replace(old, new, 1)
    changes.append("ACCDET_DEBUG -> pr_info")

    old = "#define ACCDET_INFO(format, args...) pr_debug(format, ##args)\n"
    new = "#define ACCDET_INFO(format, args...) pr_info(format, ##args) /* S3PRO_ACCDET_DIAG */\n"
    if old not in src:
        raise SystemExit("missing ACCDET_INFO macro")
    src = src.replace(old, new, 1)
    changes.append("ACCDET_INFO -> pr_info")

    old = "\tcur_eint_state = !cur_eint_state;\n"
    new = ("\tcur_eint_state = !cur_eint_state;\n"
           "\tpr_info(\"[S3PRO_ACCDET_DIAG] eint entered: toggled_state=%d type=%d\\n\",\n"
           "\t\tcur_eint_state, accdet_eint_type);\n")
    if old not in src:
        raise SystemExit("missing cur_eint_state toggle")
    src = src.replace(old, new, 1)
    changes.append("EINT after-toggle log")

    old = "\tirq_set_irq_type(accdet_irq, accdet_eint_type);\n"
    new = ("\t{\n"
           "\t\tint _s3ret = irq_set_irq_type(accdet_irq, accdet_eint_type);\n"
           "\t\tpr_info(\"[S3PRO_ACCDET_DIAG] irq_set_irq_type type=%d ret=%d state=%d\\n\",\n"
           "\t\t\taccdet_eint_type, _s3ret, cur_eint_state);\n"
           "\t}\n")
    if old not in src:
        raise SystemExit("missing irq_set_irq_type")
    src = src.replace(old, new, 1)
    changes.append("irq_set_irq_type return log")

    old = "\tenable_irq(accdet_irq);\n#endif\n}"
    if old not in src:
        raise SystemExit("missing CONFIG_ACCDET_EINT enable_irq")
    new = ("\tpr_info(\"[S3PRO_ACCDET_DIAG] eint work done: state=%d flag=%d irq=%d, enabling\\n\",\n"
           "\t\tcur_eint_state, eint_accdet_sync_flag, accdet_irq);\n"
           "\tenable_irq(accdet_irq);\n"
           "\tpr_info(\"[S3PRO_ACCDET_DIAG] eint work: enable_irq returned\\n\");\n"
           "#endif\n}")
    src = src.replace(old, new, 1)
    changes.append("EINT enable_irq log")

    if dry:
        print("[dry] " + ", ".join(changes))
        return
    open(path, "wb").write(src.encode("utf-8", "surrogateescape"))
    print("[ok] ACCDET diagnostics: " + ", ".join(changes))


if __name__ == "__main__":
    main()
