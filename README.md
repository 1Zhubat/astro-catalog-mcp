# Astro Catalog MCP

[简体中文](README.zh-CN.md) · [Quick start](#quick-start) · [Connect an AI client](#connect-an-ai-client) · [Reproduce the figures](#reproduce-the-figures) · [Contributing](CONTRIBUTING.md)

Combine astronomical catalogs, match observations to Gaia DR3 and inspect the results in TOPCAT. Use the Python CLI, a Codex skill or any AI client that can launch a local MCP server over stdio. [Browse all 17 tools](docs/mcp.md#tools).

## From two surveys to an HR diagram

This example follows **4,831 observations** in one field from catalog assembly through Gaia matching to **1,919 distinct sources** on a color–magnitude diagram. The plots use real observations. The [offline demo](#quick-start) uses seven synthetic rows and needs no survey files.

### 1. Combine SDSS and LAMOST

![Sky maps of the retained observations in the same field, with 265 from SDSS and 4,566 from LAMOST](docs/images/catalog.png)

The field spans RA 146° to 148° and Dec −2° to +1°. Both maps show the retained rows with increasing RA to the left. Points can overlap when a target was observed more than once.

We kept all **265 SDSS** observations. Of 4,619 LAMOST observations, 53 had an SDSS neighbor within 1″. Excluding those left **4,566 LAMOST** rows. Repeated observations within a survey stay in `result.fits`. With `--keep`, `intermediates/removed.csv` records each exclusion and its angular separation.

> **Try asking**
>
> Plan the star sample with a 1 arcsecond radius and SDSS priority. Run it if the inputs are ready, keep the intermediate files and show how many rows each survey contributed.

### 2. Compare Gaia DR3 matches at 1″ and 2″

![Logarithmic histogram of nearest Gaia separations. Teal shows 4,658 matches within 1 arcsecond and orange shows 61 more out to 2 arcseconds](docs/images/gaia.png)

The same **45,734 Gaia DR3 sources** were searched at both radii. Each matched observation contributes one nearest separation to the histogram. The vertical scale is logarithmic so the sparse tail beyond 1″ remains visible.

| Measurement | 1″ | 2″ |
| --- | ---: | ---: |
| Matched observations | 4,658 (96.42%) | 4,719 (97.68%) |
| Unmatched observations | 173 | 112 |
| Observations with multiple candidates | 43 | 98 |
| All candidate pairs | 4,701 | 4,818 |
| Distinct nearest Gaia IDs | 3,259 | 3,292 |

**What changed?** All 4,658 original matches kept the same nearest Gaia ID. The wider radius added 61 matched observations but only 33 previously unseen nearest IDs. Another 55 observations went from one candidate to several. A wider search can introduce chance neighbors.

The primary `result.fits` keeps all 4,831 rows in input order. In TOPCAT, use `n_gaia > 1` to inspect ambiguous rows or `n_gaia == 0` to find unmatched rows. Open `candidates.fits` for the full list of pairs. This example compares the supplied coordinates to Gaia at J2016.0 without proper-motion propagation.

> **Try asking**
>
> Match the merged table to Gaia DR3 through GAVO at 1 arcsecond. Use a 1.82 degree cone centered at RA 147°, Dec −0.5°. Reuse that Gaia table for a 2 arcsecond run, compare the matches and open the 2 arcsecond result in TOPCAT.

### 3. Plot the Gaia HR diagram

![Gaia color–magnitude diagram for 1,919 sources. A dense sequence slopes from the upper left toward the lower right, with a brighter branch above it](docs/images/hr.png)

Starting from the **1″ nearest matches**, we required **RUWE < 1.4** and **parallax / parallax_error > 10** with positive uncertainty. The 2,895 qualifying observations correspond to 1,922 distinct Gaia IDs. Three lack complete G, BP or RP photometry, leaving **1,919 plotted sources**.

Each point represents one Gaia ID. Color encodes BP − RP, increasing to the right. Brighter sources lie higher. Absolute G is estimated as `G + 5 log10(parallax in mas) − 10`. No extinction or parallax zero-point correction was applied.

> **Try asking**
>
> Return to the 1 arcsecond result. Require RUWE strictly below 1.4 and parallax signal-to-noise strictly above 10. Plot one point per Gaia ID, show the HR diagram and give me the plotting table.

## Quick start

Clone the repository or extract the [source ZIP](https://github.com/1Zhubat/astro-catalog-mcp/archive/refs/heads/main.zip). Open a terminal in the project directory with Python 3.10 or newer. The examples use PowerShell. On macOS or Linux, create the environment with `python3 -m venv .venv` and activate it with `source .venv/bin/activate`.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[mcp,test]"
python astro.py plan compose --recipe configs/demo.json
python astro.py run compose --recipe configs/demo.json
```

After installation the demo runs offline without Java, an API key or an AI client. Keep the checkout in place for the configuration and guides. CLI-only users can install with `python -m pip install -e .`.

The [demo recipe](configs/demo.json) keeps all three preferred rows and adds only observations with no neighbor within 1″.

| Observation | Nearest preferred row | Distance | Decision |
| --- | --- | ---: | --- |
| L1 | S1 | 0.54″ | Exclude, across the 360°/0° boundary |
| L2 | S1 | 0.54″ | Exclude, same neighbor as L1 |
| L3 | S2 | 1.19″ | Keep |
| L4 | S3 | Over 1″ | Keep |

Expected IDs in `result.fits` are **S1, S2, S3, L3, L4**. Each run creates a directory with the table, report, quality plot and workflow record.

## Connect an AI client

```powershell
python scripts/install_mcp.py
python scripts/verify_mcp.py
```

The installer generates launch settings under `dist/mcp/`. It edits client settings only if you select a client. The verifier exercises stdio and a local SAMP test fixture without launching TOPCAT. Follow the [client setup guide](docs/mcp.md) or install the optional Codex skill with `python scripts/install_skill.py`.

> Use astro-catalog to plan the offline demo, run it and show the quality plot. Which two rows were excluded and why?

## Reproduce the figures

Use the [current source tree](https://github.com/1Zhubat/astro-catalog-mcp/tree/main) for the [plotting example](examples/plot_workflow.py). The original survey catalogs and Gaia cache are **not bundled**. Your counts will depend on your inputs.

1. Copy [configs/example.json](configs/example.json) to `configs/local.json`. Set `data`, `catalogs.sdss` and `catalogs.lamost`. Relative data roots resolve from the project directory.
2. Supply an SDSS **stars-only CSV** with `specObjID, ra, dec, class, subclass` and a LAMOST FITS table with `obsid, ra, dec, class, subclass`. Use ICRS coordinates in degrees. The stellar workflow selects LAMOST rows with `class == "STAR"`.
3. Install Java and [STILTS](https://www.star.bristol.ac.uk/~mbt/stilts/). Set `jar` in your configuration or define `STILTS_JAR`. Run the following block in one PowerShell session from the checkout. Stop if the plan does not return `ready`.

```powershell
python astro.py inspect sdss
python astro.py inspect lamost
python astro.py plan star --sample --radius 1 --keep
$stars = python astro.py run star --sample --radius 1 --keep | ConvertFrom-Json
$one = python astro.py gaia_crossmatch $stars.result --radius 1 --cone 147 -0.5 1.82 --service gavo | ConvertFrom-Json
$two = python astro.py rerun $one.run_id --radius 2 | ConvertFrom-Json
python astro.py compare $one.run_id $two.run_id
$hr = python astro.py hr_diagram $one.result --max-ruwe 1.4 --strict-ruwe --min-snr 10 --strict-snr | ConvertFrom-Json
python examples/plot_workflow.py $stars.directory $one.directory $two.directory $hr.directory
```

- `--sample` selects the field in the first figure from your survey files. The two 1″ cuts serve different purposes. The first removes cross-survey overlaps and the second matches to Gaia.
- `--cone` uses **degrees** and `--radius` uses **arcseconds**. The first Gaia query requests the sky region from GAVO unless it is cached. Matching runs locally. The second radius reuses the saved Gaia table. The strict flags exclude equality at both quality thresholds.
- `$hr.figure` and `$hr.result` point to the default `hr.png` and plotting table. The final command renders the three presentation figures in `outputs/gallery/`. For [TOPCAT](https://www.star.bristol.ac.uk/~mbt/topcat/), set `topcat_jar` or start the desktop app, then run `python astro.py topcat_open $two.result`.

To run just the Gaia step on your own compact ICRS catalog, replace `$stars.result` with its path and omit the example cone to calculate coverage automatically. The plotting example checks the original field and cuts. For small custom FITS and CSV tables, see the [recipe guide](docs/composition.md). SAGE and quasar workflows have their own column conventions. Keep inputs, configuration and run directories together for `rerun` and `compare`.

## Data and privacy

Only synthetic tables are bundled. Public queries send the specified ADQL or sky region to the selected service. Local MCP clients can pass tool results, sample rows, file paths and charts to their model provider. Review what a client can read before connecting it to private research data. Keep local settings, outputs and credentials out of commits.

The figures use SDSS and LAMOST observations alongside data from ESA’s Gaia mission processed by the Gaia Data Processing and Analysis Consortium (DPAC). We queried [Gaia DR3 lite at GAVO](https://dc.g-vo.org/tableinfo/gaia.dr3lite). Follow each survey's data-use and acknowledgement requirements, including the [Gaia DR3 credit guidance](https://gea.esac.esa.int/archive/documentation/GDR3/Miscellaneous/sec_credit_and_citation_instructions/). Other supported services include [VizieR I/355](https://cdsarc.cds.unistra.fr/viz-bin/cat/I/355). This project is independent of the survey teams and tool providers.

## License

Astro Catalog MCP is released under the [MIT License](LICENSE). Third-party tools and survey data retain their own terms.
