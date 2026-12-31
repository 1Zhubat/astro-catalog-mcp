# Astro Catalog MCP

[中文使用指南](README.zh-CN.md) · [MCP setup and tools](docs/mcp.md) · [Contributing](CONTRIBUTING.md)

Crossmatch astronomical catalogs, query Gaia DR3, and inspect the results in TOPCAT. Run the same operations from a Python CLI or an AI client that supports local MCP servers over stdio. A Codex skill is included.

**Try this prompt after connecting your client**

> Use astro-catalog to plan the built-in offline demo, run it, and show the quality plot. Explain which records were dropped and why.

## Try it offline

From a source checkout with Python 3.10 or newer, create a virtual environment. The following commands use Windows PowerShell. On macOS or Linux, use `python3` to create the environment and `source .venv/bin/activate` to activate it.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[mcp,test]"
python astro.py plan compose --recipe configs/demo.json
python astro.py run compose --recipe configs/demo.json
```

Once dependencies are installed, the demo works without a network, API key, Java, local survey archive or AI client. Run commands from the checkout. Keep it in place because the server reads its configuration and guides there. For CLI-only use, install with `python -m pip install -e .`.

The [demo recipe](configs/demo.json) takes seven synthetic observations across two CSV files. It keeps all three rows from the preferred catalog and adds only rows without a neighbor within one arcsecond.

| Observation | Nearest preferred row | Distance | Decision |
| --- | --- | ---: | --- |
| L1 | S1 | 0.54″ | Exclude, across the 360°/0° boundary |
| L2 | S1 | 0.54″ | Exclude, same neighbor as L1 |
| L3 | S2 | 1.19″ | Keep |
| L4 | S3 | Over 1″ | Keep |

Expected IDs in `result.fits` are **S1, S2, S3, L3, L4**. Check the returned output directory for the FITS table, report, diagnostic plot and workflow record. A new run creates a new directory.

## Connect an AI client

```powershell
python scripts/install_mcp.py
python scripts/verify_mcp.py
```

The first command generates machine-specific launch definitions under `dist/mcp/`. It only edits client settings when you explicitly select a client. The second exercises the stdio transport with a synthetic sample and a loopback SAMP fixture. It does not launch TOPCAT. [Configure a client and browse all 17 tools](docs/mcp.md).

## Use your data

- **Custom catalogs.** Select, rename, filter, join by ID or sky position, or stack small FITS and CSV tables. See the [recipe reference in Chinese](docs/composition.md).
- **Survey workflows.** Copy [the example](configs/example.json) to `configs/local.json` and point it at your own files. The LAMOST/SDSS workflow requires Java and [STILTS](https://www.star.bristol.ac.uk/~mbt/stilts/). SAGE and quasar workflows use their own column conventions. Inspect headers first.
- **Gaia DR3.** Download a public region, match locally and retain every primary row. A second FITS file contains all candidate pairs. The following example sends a sky-region query to a remote service. The demo CSV uses degrees.

```powershell
python astro.py gaia_query --cone 147 -0.5 0.02
```

Use `gaia_crossmatch` with your own compact ICRS table. A cone radius is in **degrees**. A match radius is in **arcseconds**. Repeated observations may point to one Gaia source. Matching uses catalog coordinates at their supplied epochs. Propagation is a separate operation. An HR diagram based on inverse parallax does not include extinction or zero-point corrections.

- **Desktop.** To send a FITS or VOTable file to [TOPCAT](https://www.star.bristol.ac.uk/~mbt/topcat/), use `topcat_open`. Set `topcat_jar` in your local configuration if you want the tool to launch TOPCAT. `samp_send` requires a running local client.
- **Reproducibility.** Keep the run directory, original inputs and configuration together. `rerun` checks the recorded inputs and environment. `compare` reports changes for comparable workflows.

## Data and privacy

Only synthetic tables are bundled. Public queries send the specified ADQL or sky region to the selected service. Local MCP clients can pass tool results, sample rows, file paths and charts to their model provider. Review what a client can read before connecting it to private research data. Keep local settings, outputs and credentials out of commits.

Check each survey's data-use and acknowledgement requirements for research outputs. See the [Gaia DR3 credit guidance](https://gea.esac.esa.int/archive/documentation/GDR3/Miscellaneous/sec_credit_and_citation_instructions/), [GAVO Gaia DR3 lite](https://dc.g-vo.org/tableinfo/gaia.dr3lite) and [VizieR I/355](https://cdsarc.cds.unistra.fr/viz-bin/cat/I/355). This project is independent of the survey teams and tool providers.

## License

Astro Catalog MCP is released under the [MIT License](LICENSE). Third-party tools and survey data retain their own terms.
