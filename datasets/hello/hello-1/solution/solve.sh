#!/bin/bash
set -eu
cd /app && python3 -m env.hello_server --call hello
