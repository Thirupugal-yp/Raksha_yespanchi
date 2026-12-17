print("FAILED" if failed else "ALL PASS", failed, flush=True)
os._exit(1 if failed else 0)
