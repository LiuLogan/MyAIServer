#!/bin/sh
# 由 scripts/service.ps1 -Action start 通过 flock 启动，阻止 WSL 在 Windows 锁屏/无会话时空闲关闭。
# scripts/service.ps1 -Action stop 会删除 /run/owu-mobile-active，本循环在 5 秒内退出。
while test -f /run/owu-mobile-active; do sleep 5; done