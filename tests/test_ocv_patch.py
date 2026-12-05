#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""patch_battery_ocv.py 回归测试：表的真实性、补丁正确性、幂等性。"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import ocv_data

PATCH = os.path.join(ROOT, "scripts", "patch_battery_ocv.py")

# 未打补丁的源码副本（项目里的 ktree）
SRC = (r"C:\Users\momei\Documents\deepseek-harness\default-workspace\work\ktree"
       r"\android_kernel_bbk_h3000s-lineage-15.1-h3000s\drivers\power\mt81xx\mt_bm_data.c")
REL = os.path.join("drivers", "power", "mt81xx", "mt_bm_data.c")


class TestOcvData(unittest.TestCase):
    def test_saddles_70(self):
        self.assertEqual(ocv_data.SADDLES, 70)
        for n in ("t0", "t1", "t2", "t3"):
            self.assertEqual(len(getattr(ocv_data, "BATTERY_PROFILE_" + n.upper())), 70)
            self.assertEqual(len(getattr(ocv_data, "R_PROFILE_" + n.upper())), 70)

    def test_factory_full_charge_4324(self):
        """原厂满电 4324mV（p1v1 只有 4082mV，这是修 bug 的关键证据）"""
        for n in ("t0", "t1", "t2", "t3"):
            self.assertEqual(getattr(ocv_data, "BATTERY_PROFILE_" + n.upper())[0],
                             (0, 4324))

    def test_monotonic(self):
        for n in ("t0", "t1", "t2", "t3"):
            t = getattr(ocv_data, "BATTERY_PROFILE_" + n.upper())
            self.assertEqual(t[0][0], 0)
            self.assertEqual(t[-1][0], 100)
            for i in range(1, 70):
                self.assertGreaterEqual(t[i][0], t[i - 1][0])
                self.assertLessEqual(t[i][1], t[i - 1][1])


@unittest.skipUnless(os.path.isfile(SRC), "内核源码树不存在，跳过补丁集成测试")
class TestOcvPatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ocvtest_")
        os.makedirs(os.path.join(self.tmp, os.path.dirname(REL)))
        shutil.copy(SRC, os.path.join(self.tmp, REL))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_patch(self, *args):
        return subprocess.run([sys.executable, PATCH, self.tmp, *args],
                              capture_output=True, text=True)

    def test_apply_and_idempotent(self):
        r = self.run_patch()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("替换", r.stdout)
        # 幂等：第二跑应跳过
        r2 = self.run_patch()
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("跳过", r2.stdout)

        with open(os.path.join(self.tmp, REL), encoding="utf-8") as fh:
            text = fh.read()
        self.assertEqual(text.count("S3PRO: 原厂 OCV 曲线"), 1)
        a = text.find("void ariel8_custom_battery_init")
        b = text.find("struct mt_bm_item", a)
        body = text[a:b]
        self.assertNotIn("= p1v1_custom_battery_profile", body)
        self.assertNotIn("= p1v1_custom_r_profile", body)
        self.assertEqual(body.count("= s3pro_custom_"), 10)
        # 每张表 70 项，括号平衡
        self.assertEqual(text.count("{") - text.count("}"), 0)
        for n in ("t0", "t1", "t2", "t3"):
            m = re.search(r"s3pro_custom_battery_profile_%s\[\] = \{(.*?)\n\};" % n,
                          text, re.S)
            self.assertEqual(len(re.findall(r"\{", m.group(1))), 70)

    def test_dry_run_does_not_modify(self):
        with open(os.path.join(self.tmp, REL), "rb") as fh:
            before = fh.read()
        r = self.run_patch("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.tmp, REL), "rb") as fh:
            after = fh.read()
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main(verbosity=2)
