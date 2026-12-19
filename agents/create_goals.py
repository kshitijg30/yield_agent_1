#!/usr/bin/env python3
"""Create the two demo goals (idempotent by title)."""
import sys; sys.path.insert(0,__import__("os").path.dirname(__file__))
from yapi import *
GOALS=[("Book meetings with UK and US CNC shop owners","meeting_booked",5),
       ("Find physical-data buyers at robotics labs","exported",20)]
ck=cookie()
ex=call(ck,"/api/goals"); ex=ex.get("goals",ex) if isinstance(ex,dict) else ex
have={g["title"] for g in ex}
for t,m,n in GOALS:
    if t not in have: call(ck,"/api/goals",{"title":t,"success_metric":m,"target":n}); print("created",t)
    else: print("exists",t)
