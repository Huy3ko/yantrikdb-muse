"""Synthetic example. Run: python examples/basic_usage.py"""
from yantrikdb_muse import MuseMemory

mem = MuseMemory("/tmp/yantrikdb-muse-example.db")
print(mem.record("Alex lives in Berlin and works as a carpenter."))
print(mem.record("Maria wohnt in Hamburg und fährt ein blaues Fahrrad."))
print(mem.recall("Where does Alex live?"))
print(mem.recall("Wo wohnt Maria?"))
print(mem.digest()["stats"]["active_memories"], "active memories")
print(mem.export_markdown())
