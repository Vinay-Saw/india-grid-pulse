# Dashboard icons and header illustration

PNG images placed on the Looker Studio report. The report loads them by URL from this folder
(`https://raw.githubusercontent.com/Vinay-Saw/india-grid-pulse/main/docs/img/dashboard-icons/<file>`),
so **keep the file names unchanged** or the images break on the dashboard.
The SVG each PNG was rendered from is in `src/` (re-render with `rsvg-convert -w <px> -h <px>`).

| File | Used for | Shown at | Icon source |
| --- | --- | --- | --- |
| `nav-overview-navy.png` / `-white.png` | Sidebar button "Overview" (navy = inactive, white = active page) | 22 × 22 px | Tabler `layout-dashboard` |
| `nav-hubs-navy.png` / `-white.png` | Sidebar button "Renewable Hubs" | 22 × 22 px | Tabler `windmill` |
| `nav-quality-navy.png` / `-white.png` | Sidebar button "Model & Data Quality" | 22 × 22 px | Tabler `shield-check` |
| `kpi-peak-demand.png` | Scorecard "Highest peak demand" (blue) | 40 × 40 px | Tabler `bolt` |
| `kpi-energy-met.png` | Scorecard "Energy met" (purple) | 40 × 40 px | Tabler `plug-connected` |
| `kpi-renewable-share.png` | Scorecard "Renewable share" (teal) | 40 × 40 px | Tabler `leaf` |
| `kpi-solar-share.png` | Scorecard "Solar share" (amber) | 40 × 40 px | Tabler `sun` |
| `header-illustration.png` | Decorative header artwork (turbines, solar panels, sun, hills) | 200 × 56 px | Material Design Icons `wind-turbine`, `solar-panel-large`; hills and sun drawn for this project |

How they sit in the report:

- Nav icons are placed at x = 28 on each 176 × 44 sidebar button. The navy icons are report-level and link to their page, so a click on the icon still navigates. The white icon is page-level and sits on that page's blue (active) button.
- Looker buttons only centre their text. To line the labels up 44 px from the button's left edge, the labels carry spaces: 12 leading spaces before "Model & Data Quality", 5 before "Renewable Hubs", and 9 trailing spaces after "Overview". Keep them if you rename a button.
- KPI icons sit at the right of each scorecard (card x + 272, y = 128).
- Every image has a transparent background and no border. The report theme gives new images a white background and a 1 px border, so change both on any image you add.

PNGs are rendered at 3× (icons) or 4× (illustration) so they stay sharp when Looker scales them.
Colours follow the dashboard palette: navy `#14213D`, blue `#2478F2`, teal `#0F9F8F`, amber `#D97706`, purple `#9562DC`.

## Licences

- **Tabler Icons**: MIT License, © Paweł Kuna. https://github.com/tabler/tabler-icons
- **Material Design Icons** (Pictogrammers): Apache License 2.0. https://github.com/Templarian/MaterialDesign
- The compositions (tinted circles, colours, header scene) are part of this project and MIT-licensed like the rest of the repository.

Icon SVGs were taken from the All SVG Icons index (allsvgicons.com), which serves these open-source sets.
