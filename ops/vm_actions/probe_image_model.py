#!/usr/bin/env python3
"""Owner-only read-only probe for image-capable Direct HTTP comment models.

Sends a few randomly selected synthetic digit JPEGs (no captured screen, no
viewer data) to the fixed candidate models and records only fixed
status/failure-kind fields in a bounded state file for the read-only
diagnostics projection. Never prints or stores model output, prompts,
credentials or raw exceptions.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from docich.llm import direct_http, providers  # noqa: E402
from docich.llm.contracts import LlmError  # noqa: E402
from docich.llm.policy import parse_agents  # noqa: E402
from docich.comment.screen_context import read_scene  # noqa: E402

DEFAULT_OUTPUT = "/home/ubuntu/soren/tmp/state/comment_screen_probe.json"
DEFAULT_SCENE = "/home/ubuntu/docich/run-soren-live/game_switch.json"
DEFAULT_MODELS = "opencode-go-api:muse-ember-1.1,openrouter-api:openai/gpt-4.1-nano"
PROBE_PROMPT = "The image contains a single digit. Reply with only that digit."
PROBE_CHALLENGES = 3
_OPENROUTER_PROBE_KEYS = (
    "OPENROUTER_API_KEY",
    "OPENROUTER_API_KEY_FILE",
    "DOCICH_CHAT_OPENROUTER_UPSTREAM",
    "DOCICH_CHAT_OPENROUTER_BILLING_MODE",
)
# Generated offline, never production frames: 7-segment digits on white.
CHALLENGE_IMAGES = (
    ("1", (
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEPERETFhwXExQaFRERGCEYGh0dHx8fExciJCIeJBweHx7/"
        "2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh7/wAARCABAAEADASIAAhEBAxEB/8QA"
        "HwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkK"
        "FhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
        "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC"
        "AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE"
        "hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD7LooooAKK"
        "KKACiiigAor8mvjt/wAlv8ef9jJqP/pTJX6ZfAn/AJIh4D/7FvTv/SaOgDs6KKKACiiigAooooA/Jr47f8lv8ef9jJqP/pTJX6ZfAn/kiHgP/sW9O/8ASaOv"
        "lP4lfsifEnxL8RfEviOx1vwlHaarq91ewJNdXAkVJZmdQwEBAbDDOCRnua+v/hrol14a+HXhrw5fSQyXelaRa2U7wkmNnihVGKkgErlTjIBx2FAHQUUUUAFF"
        "FFABRRRQB8m+O/2yv+EX8ca94Z/4Vx9r/sjUrix+0f23s83ypWTft8g7c7c4ycZ6mvpnwJrv/CUeB9B8TfZfsn9r6bb332fzN/lebEr7N2BuxuxnAzjoK/LP"
        "47f8lv8AHn/Yyaj/AOlMlfpl8Cf+SIeA/wDsW9O/9Jo6AOzooooAKKKKACiiigD8mvjt/wAlv8ef9jJqP/pTJX6ZfAn/AJIh4D/7FvTv/SaOp7/4ZfDa/vri"
        "+vvh74Suru5laaeebRrd5JXY5Z2YplmJJJJ5JNdNYWlrYWNvY2NtDa2ltEsMEEMYSOJFGFRVHCqAAABwAKAP/9k="
    )),
    ("2", (
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEPERETFhwXExQaFRERGCEYGh0dHx8fExciJCIeJBweHx7/"
        "2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh7/wAARCABAAEADASIAAhEBAxEB/8QA"
        "HwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkK"
        "FhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
        "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC"
        "AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE"
        "hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD7LrzP46fG"
        "vwr8Hv7H/wCEm0/Wrv8Atfz/ALP/AGdDE+3yvL3bt8iYz5q4xnoenf0yvAP2wfgp4q+MP/CLf8IzqGi2n9kfa/tH9ozSpu83ydu3ZG+ceU2c46jr2AMX/htX"
        "4Wf9ADxn/wCAdt/8kUf8Nq/Cz/oAeM//AADtv/kivGf+GKvin/0H/Bn/AIGXP/yPR/wxV8U/+g/4M/8AAy5/+R6APZv+G1fhZ/0APGf/AIB23/yRR/w2r8LP"
        "+gB4z/8AAO2/+SK8Z/4Yq+Kf/Qf8Gf8AgZc//I9H/DFXxT/6D/gz/wADLn/5HoA+oPgp+0L4L+LPiq58OeHNM8QWt3bWL3rvfwQpGUV40IBSVzuzIvbGAea9"
        "fr8evFmiXXhrxVq3hy+khku9KvprKd4STGzxOUYqSASuVOMgHHYV+qXwJ/5Ih4D/AOxb07/0mjoA7OiivM/jp8a/Cvwe/sf/AISbT9au/wC1/P8As/8AZ0MT"
        "7fK8vdu3yJjPmrjGeh6dwD0yivmb/htX4Wf9ADxn/wCAdt/8kUf8Nq/Cz/oAeM//AADtv/kigD6Zor5m/wCG1fhZ/wBADxn/AOAdt/8AJFH/AA2r8LP+gB4z"
        "/wDAO2/+SKAPjP47f8lv8ef9jJqP/pTJX6ZfAn/kiHgP/sW9O/8ASaOvzz8PeCtV+P3xv8X/APCHXFlYfbLm91uP+1naPED3Iwp8tZPn/fLxyODz0z+j/wAN"
        "dEuvDXw68NeHL6SGS70rSLWyneEkxs8UKoxUkAlcqcZAOOwoA6Cvzn/bV+K//CwfHC+Gf7B/s3/hENS1Gx+0fbPO+1/vUTft2Ls/1GcZb73Xjn9GK/Jr47f8"
        "lv8AHn/Yyaj/AOlMlAHqfhP9kT4k+JfCuk+I7HW/CUdpqtjDewJNdXAkVJUDqGAgIDYYZwSM9zWn/wAMVfFP/oP+DP8AwMuf/kevsz4E/wDJEPAf/Yt6d/6T"
        "R12dAHwB/wAMVfFP/oP+DP8AwMuf/kej/hir4p/9B/wZ/wCBlz/8j19/0UAfMH7Jv7PXjT4TfEXUPEfiPU/D91aXOkSWSJYTzPIHaaFwSHiQbcRt3zkjivp+"
        "iigAr8mvjt/yW/x5/wBjJqP/AKUyV+stfNv7VP7Od18SL7Rr7wFZeEtDu4pbubVp5ojbSXjymIq7NFExkYFZCS3OX75NAHMfDX9rv4beGvh14a8OX2ieLZLv"
        "StItbKd4bW3MbPFCqMVJnBK5U4yAcdhXQf8ADavws/6AHjP/AMA7b/5Irxn/AIYq+Kf/AEH/AAZ/4GXP/wAj0f8ADFXxT/6D/gz/AMDLn/5HoA9m/wCG1fhZ"
        "/wBADxn/AOAdt/8AJFH/AA2r8LP+gB4z/wDAO2/+SK8Z/wCGKvin/wBB/wAGf+Blz/8AI9H/AAxV8U/+g/4M/wDAy5/+R6APqD4KftC+C/iz4qufDnhzTPEF"
        "rd21i96738EKRlFeNCAUlc7syL2xgHmvX6+YP2Tf2evGnwm+IuoeI/Eep+H7q0udIkskSwnmeQO00LgkPEg24jbvnJHFfT9AH//Z"
    )),
    ("4", (
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEPERETFhwXExQaFRERGCEYGh0dHx8fExciJCIeJBweHx7/"
        "2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh7/wAARCABAAEADASIAAhEBAxEB/8QA"
        "HwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkK"
        "FhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
        "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC"
        "AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE"
        "hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD7Loor8mvj"
        "t/yW/wAef9jJqP8A6UyUAfrLRXGfAn/kiHgP/sW9O/8ASaOuzoAKKKKACivya+O3/Jb/AB5/2Mmo/wDpTJX6ZfAn/kiHgP8A7FvTv/SaOgDs6/Jr47f8lv8A"
        "Hn/Yyaj/AOlMlfrLX5qfte/C/X/AfxFvfEer3mmT2nizV9RvbBLWR2kjTzg+JQyKA2Jl+6WGQeemQD74+BP/ACRDwH/2Lenf+k0ddnXyN8Nf2u/ht4a+HXhr"
        "w5faJ4tku9K0i1sp3htbcxs8UKoxUmcErlTjIBx2FdB/w2r8LP8AoAeM/wDwDtv/AJIoA+maK+Zv+G1fhZ/0APGf/gHbf/JFH/Davws/6AHjP/wDtv8A5IoA"
        "+M/jt/yW/wAef9jJqP8A6UyV+mXwJ/5Ih4D/AOxb07/0mjr88/D3grVfj98b/F//AAh1xZWH2y5vdbj/ALWdo8QPcjCny1k+f98vHI4PPTP6P/DXRLrw18Ov"
        "DXhy+khku9K0i1sp3hJMbPFCqMVJAJXKnGQDjsKAOgrwD9sH4KeKvjD/AMIt/wAIzqGi2n9kfa/tH9ozSpu83ydu3ZG+ceU2c46jr29/ooA+AP8Ahir4p/8A"
        "Qf8ABn/gZc//ACPR/wAMVfFP/oP+DP8AwMuf/kevv+igD4A/4Yq+Kf8A0H/Bn/gZc/8AyPR/wxV8U/8AoP8Agz/wMuf/AJHr7/ooA/Mf4O+PLr9nn4w+I3vt"
        "Eh1+7s4rrQ54ob0wR70uE3SK5jYlcwkAFQSGzxjFfo/4E13/AISjwPoPib7L9k/tfTbe++z+Zv8AK82JX2bsDdjdjOBnHQV+Wfx2/wCS3+PP+xk1H/0pkr9M"
        "vgT/AMkQ8B/9i3p3/pNHQB2dFFFABRRRQAUUUUAfk18dv+S3+PP+xk1H/wBKZK/TL4E/8kQ8B/8AYt6d/wCk0dT3/wAMvhtf31xfX3w98JXV3cytNPPNo1u8"
        "krscs7MUyzEkkk8kmumsLS1sLG3sbG2htbS2iWGCCGMJHEijCoqjhVAAAA4AFAH/2Q=="
    )),
    ("7", (
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEPERETFhwXExQaFRERGCEYGh0dHx8fExciJCIeJBweHx7/"
        "2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh7/wAARCABAAEADASIAAhEBAxEB/8QA"
        "HwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkK"
        "FhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
        "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC"
        "AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE"
        "hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD7LrzP46fG"
        "vwr8Hv7H/wCEm0/Wrv8Atfz/ALP/AGdDE+3yvL3bt8iYz5q4xnoenf0yvAP2wfgp4q+MP/CLf8IzqGi2n9kfa/tH9ozSpu83ydu3ZG+ceU2c46jr2AMX/htX"
        "4Wf9ADxn/wCAdt/8kUf8Nq/Cz/oAeM//AADtv/kivGf+GKvin/0H/Bn/AIGXP/yPR/wxV8U/+g/4M/8AAy5/+R6APZv+G1fhZ/0APGf/AIB23/yRR/w2r8LP"
        "+gB4z/8AAO2/+SK8Z/4Yq+Kf/Qf8Gf8AgZc//I9H/DFXxT/6D/gz/wADLn/5HoA+oPgp+0L4L+LPiq58OeHNM8QWt3bWL3rvfwQpGUV40IBSVzuzIvbGAea9"
        "fr8evFmiXXhrxVq3hy+khku9KvprKd4STGzxOUYqSASuVOMgHHYV+qXwJ/5Ih4D/AOxb07/0mjoA7OiiigAooooAKKKKAPya+O3/ACW/x5/2Mmo/+lMlfpl8"
        "Cf8AkiHgP/sW9O/9Jo6+U/iV+yJ8SfEvxF8S+I7HW/CUdpqur3V7Ak11cCRUlmZ1DAQEBsMM4JGe5r6/+GuiXXhr4deGvDl9JDJd6VpFrZTvCSY2eKFUYqSA"
        "SuVOMgHHYUAdBRRRQAUUUUAFFFFAHyb47/bK/wCEX8ca94Z/4Vx9r/sjUrix+0f23s83ypWTft8g7c7c4ycZ6mvpnwJrv/CUeB9B8TfZfsn9r6bb332fzN/l"
        "ebEr7N2BuxuxnAzjoK/LP47f8lv8ef8AYyaj/wClMlfpl8Cf+SIeA/8AsW9O/wDSaOgDs6KKKACiiigAooooA/Jr47f8lv8AHn/Yyaj/AOlMlfpl8Cf+SIeA"
        "/wDsW9O/9Jo6nv8A4ZfDa/vri+vvh74Suru5laaeebRrd5JXY5Z2YplmJJJJ5JNdNYWlrYWNvY2NtDa2ltEsMEEMYSOJFGFRVHCqAAABwAKAP//Z"
    )),
    ("9", (
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEPERETFhwXExQaFRERGCEYGh0dHx8fExciJCIeJBweHx7/"
        "2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh7/wAARCABAAEADASIAAhEBAxEB/8QA"
        "HwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkK"
        "FhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
        "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC"
        "AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE"
        "hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD7LrzP46fG"
        "vwr8Hv7H/wCEm0/Wrv8Atfz/ALP/AGdDE+3yvL3bt8iYz5q4xnoenf0yvya+O3/Jb/Hn/Yyaj/6UyUAfZn/Davws/wCgB4z/APAO2/8Akij/AIbV+Fn/AEAP"
        "Gf8A4B23/wAkV4N4T/ZE+JPiXwrpPiOx1vwlHaarYw3sCTXVwJFSVA6hgICA2GGcEjPc1p/8MVfFP/oP+DP/AAMuf/kegD2b/htX4Wf9ADxn/wCAdt/8kUf8"
        "Nq/Cz/oAeM//AADtv/kivGf+GKvin/0H/Bn/AIGXP/yPR/wxV8U/+g/4M/8AAy5/+R6APqD4KftC+C/iz4qufDnhzTPEFrd21i96738EKRlFeNCAUlc7syL2"
        "xgHmvX6/HrxZol14a8Vat4cvpIZLvSr6ayneEkxs8TlGKkgErlTjIBx2Ffql8Cf+SIeA/wDsW9O/9Jo6AOzr8mvjt/yW/wAef9jJqP8A6UyV+stfmp+178L9"
        "f8B/EW98R6veaZPaeLNX1G9sEtZHaSNPOD4lDIoDYmX7pYZB56ZAPvj4E/8AJEPAf/Yt6d/6TR12dfI3w1/a7+G3hr4deGvDl9oni2S70rSLWyneG1tzGzxQ"
        "qjFSZwSuVOMgHHYV0H/Davws/wCgB4z/APAO2/8AkigD6Zor5m/4bV+Fn/QA8Z/+Adt/8kUf8Nq/Cz/oAeM//AO2/wDkigD4z+O3/Jb/AB5/2Mmo/wDpTJX6"
        "ZfAn/kiHgP8A7FvTv/SaOvzz8PeCtV+P3xv8X/8ACHXFlYfbLm91uP8AtZ2jxA9yMKfLWT5/3y8cjg89M/o/8NdEuvDXw68NeHL6SGS70rSLWyneEkxs8UKo"
        "xUkAlcqcZAOOwoA6CvAP2wfgp4q+MP8Awi3/AAjOoaLaf2R9r+0f2jNKm7zfJ27dkb5x5TZzjqOvb3+igD4A/wCGKvin/wBB/wAGf+Blz/8AI9H/AAxV8U/+"
        "g/4M/wDAy5/+R6+/6KAPgD/hir4p/wDQf8Gf+Blz/wDI9H/DFXxT/wCg/wCDP/Ay5/8Akevv+igD8x/g748uv2efjD4je+0SHX7uziutDnihvTBHvS4TdIrm"
        "NiVzCQAVBIbPGMV+j/gTXf8AhKPA+g+Jvsv2T+19Nt777P5m/wArzYlfZuwN2N2M4GcdBX5Z/Hb/AJLf48/7GTUf/SmSv0y+BP8AyRDwH/2Lenf+k0dAHZ15"
        "n8dPjX4V+D39j/8ACTafrV3/AGv5/wBn/s6GJ9vleXu3b5ExnzVxjPQ9O/pleAftg/BTxV8Yf+EW/wCEZ1DRbT+yPtf2j+0ZpU3eb5O3bsjfOPKbOcdR17AG"
        "L/w2r8LP+gB4z/8AAO2/+SKP+G1fhZ/0APGf/gHbf/JFeM/8MVfFP/oP+DP/AAMuf/kej/hir4p/9B/wZ/4GXP8A8j0Aezf8Nq/Cz/oAeM//AADtv/kij/ht"
        "X4Wf9ADxn/4B23/yRXjP/DFXxT/6D/gz/wADLn/5Ho/4Yq+Kf/Qf8Gf+Blz/API9AHg3xK1u18S/EXxL4jsY5o7TVdXur2BJgBIqSzM6hgCQGwwzgkZ7mv1F"
        "+BP/ACRDwH/2Lenf+k0deAfs4/ssar4L8cXmqfEa28GeJNJl017eG12Nd7JzLEyybJoQowquMg5+bHQmvqywtLWwsbexsbaG1tLaJYYIIYwkcSKMKiqOFUAA"
        "ADgAUAf/2Q=="
    )),
)


def _write_result(path: Path, result: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary_path = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def _select_challenges():
    count = min(PROBE_CHALLENGES, len(CHALLENGE_IMAGES))
    return secrets.SystemRandom().sample(list(CHALLENGE_IMAGES), count)


def _probe_answer_ok(output, expected: str) -> bool:
    if not isinstance(output, str):
        return False
    match = re.fullmatch(r"\s*([0-9])\s*", output)
    return bool(match and match.group(1) == expected)


def _probe_provider_env(spec, env: dict[str, str]) -> dict[str, str]:
    """Fill only the fixed probe's OpenRouter settings from the owner env file.

    The general provider/gateway environment is not widened: this copy is
    used for one synthetic probe request and never written to os.environ.
    """
    filled = providers._direct_env(spec, env)
    if spec.provider == "openrouter-api":
        home = filled.get("HOME") or os.environ.get("HOME", "")
        if home:
            path = os.path.join(home, "soren", ".env")
            for key, value in providers._env_values_from_file(
                    path, _OPENROUTER_PROBE_KEYS).items():
                if not filled.get(key):
                    filled[key] = value
    return filled


def probe_model(raw: str, env: dict[str, str], *, challenges=None) -> dict:
    """Send the synthetic image challenge(s); return fixed metadata only."""
    try:
        specs = parse_agents(raw, env)
        if len(specs) != 1:
            return {"model": raw, "status": "failed", "failure_kind": "invalid_config"}
        spec = specs[0]
        provider_env = _probe_provider_env(spec, env)
        settings = direct_http.direct_settings_from_env(
            spec.provider.removesuffix("-api"), spec.model or "", provider_env)
        selected = list(challenges) if challenges is not None else _select_challenges()
        if not selected:
            return {"model": raw, "status": "failed", "failure_kind": "invalid_config"}
        for expected, image_b64 in selected:
            messages = [{"role": "user", "content": [
                {"type": "text", "text": PROBE_PROMPT},
                {"type": "image_url", "image_url": {
                    "url": "data:image/jpeg;base64," + image_b64}},
            ]}]
            output = direct_http.complete_chat_once(
                settings, messages, 30, raw_reply=True, limits="generation")
            if not isinstance(output, str) or not output.strip():
                return {"model": raw, "status": "failed", "failure_kind": "empty_output"}
            if not _probe_answer_ok(output, expected):
                return {"model": raw, "status": "failed", "failure_kind": "image_challenge_failed"}
        return {"model": raw, "status": "ok", "failure_kind": None}
    except direct_http.DirectChatError as exc:
        return {"model": raw, "status": "failed", "failure_kind": exc.reason}
    except LlmError:
        return {"model": raw, "status": "failed", "failure_kind": "invalid_config"}
    except Exception:
        return {"model": raw, "status": "failed", "failure_kind": "probe_error"}


def collect(*, models: str, scene_file: str, env: dict[str, str]) -> dict:
    try:
        import PIL.Image  # noqa: F401
        pillow = True
    except Exception:
        pillow = False
    try:
        read_scene(Path(scene_file))
        scene_ready = True
    except Exception:
        scene_ready = False
    candidates = [item.strip() for item in models.split(",") if item.strip()]
    results = [probe_model(model, env) for model in candidates[:4]]
    return {
        "version": 1,
        "generated_at": int(time.time()),
        "pillow": pillow,
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "scene_ready": scene_ready,
        "models": results,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--scene-file", default=DEFAULT_SCENE)
    parser.add_argument("--models", default=DEFAULT_MODELS)
    args = parser.parse_args(argv)
    result = collect(models=args.models, scene_file=args.scene_file, env=dict(os.environ))
    _write_result(Path(args.output), result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
