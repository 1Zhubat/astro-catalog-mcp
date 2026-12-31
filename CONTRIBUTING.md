# Contributing

Use small synthetic datasets when reporting a bug or adding a regression test. Include the Python version, command or tool name, expected result and actual result. For sky matches, give the coordinate frame, epoch, units, search radius and duplicate policy. Keep identifiers exact.

From the checkout, install the development dependencies and run the offline suite.

```sh
python -m pip install -e ".[mcp,test]"
python -m pytest -q -m "not real"
python scripts/verify_mcp.py
```

The stellar integration tests skip when Java or STILTS is missing. Real-data checks depend on a local reference sample. The default MCP smoke test uses a short-lived SAMP fixture on the loopback interface.

Before opening a pull request, review the complete file list and diff. Exclude credentials, personal paths, client configuration, survey data, downloaded tables, JARs, virtual environments and generated results. If you add or change an MCP tool, update its input schema, offline tests and the [tool list](docs/mcp.md).
