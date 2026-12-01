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

PNGs are rendered at 3× (icons) or 4× (illustration) so they stay sharp when Looker scales them.
Colours follow the dashboard palette: navy `#14213D`, blue `#2478F2`, teal `#0F9F8F`, amber `#D97706`, purple `#9562DC`.

## Licences

- **Tabler Icons**: MIT License, © Paweł Kuna. https://github.com/tabler/tabler-icons
- **Material Design Icons** (Pictogrammers): Apache License 2.0. https://github.com/Templarian/MaterialDesign
- The compositions (tinted circles, colours, header scene) are part of this project and MIT-licensed like the rest of the repository.

Icon SVGs were taken from the All SVG Icons index (allsvgicons.com), which serves these open-source sets.
