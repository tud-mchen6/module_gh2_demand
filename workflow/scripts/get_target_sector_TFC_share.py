import pandas as pd
import glob
import os
import numpy as np

# Sectors whose per-capita TFC is bounded below (floor) and above (cap)
FLOORED_CAPPED_SECTORS = ["RESIDENT", "COMMPUB"]
# Sectors that are only capped
CAPPED_SECTORS = ["TOTTRANS", "AGRICULT", "FISHING"]
# Sectors that can grow without limit
UNLIMITED_SECTORS = ["TOTIND", "NONENUSE", "ONONSPEC"]
# Order in which sectors give up TFC when the total is too high (e.g. after raising
# a sector to its floor): unlimited sectors first, then capped ones. Floored sectors
# only give up TFC (down to their floor) as a last resort.
SHORTFALL_GROUPS = [UNLIMITED_SECTORS, CAPPED_SECTORS, FLOORED_CAPPED_SECTORS]
# Sectors that receive TFC when the total is too low (e.g. after capping a sector).
# Residential only receives TFC as a last resort.
EXCESS_GROUPS = [CAPPED_SECTORS + ["COMMPUB"] + UNLIMITED_SECTORS, ["RESIDENT"]]


def redistribute(x, target, lo, hi, shortfall_groups, excess_groups, label=""):
    """
    Adjust the per-capita sectoral TFC so that it sums to the target, while keeping
    every sector within its bounds.

    The gap between the target and the current sum is closed group by group: sectors in
    the first group take it first, and the next group only takes what is left once all
    sectors of the previous group hit their bounds. Within a group, the gap is split
    proportionally to the current size of each sector, so their relative mix is kept.

    If the floors alone exceed the target, the floors are scaled down together so that
    an output still exists, and a warning is printed.

    Parameters:
    - x: pd.Series - TFC per capita by sector (GJ/capita).
    - target: float - Target total TFC per capita (GJ/capita).
    - lo, hi: pd.Series - Lower and upper bounds by sector (GJ/capita). Use 0 and np.inf
        for unbounded sectors.
    - shortfall_groups: list of lists - Sectors that give up TFC, in order of priority.
    - excess_groups: list of lists - Sectors that receive TFC, in order of priority.
    - label: str - Name used in warnings, e.g. the country code.

    Returns:
    - pd.Series - Adjusted TFC per capita by sector, summing to the target.
    """
    tol = 1e-9
    x, lo, hi = x.astype(float).copy(), lo.astype(float).copy(), hi.astype(float).copy()
    if lo.sum() > target:
        print(
            f"Input warning: in {label}, sector floors ({lo.sum():.2f} GJ/capita) exceed "
            f"the target TFC ({target:.2f} GJ/capita); floors are scaled down together."
        )
        lo = lo * target / lo.sum()
    x = x.clip(lo, hi)
    # Clipping each step only shrinks the move, so the gap never changes sign
    groups = excess_groups if target > x.sum() else shortfall_groups
    for group in groups:
        in_group = x.index.isin(group)
        # Each round either closes the gap or pins at least one more sector to a bound
        for _ in range(len(group) + 1):
            gap = target - x.sum()
            if abs(gap) < tol:
                return x
            movable = (x < hi) if gap > 0 else (x > lo)
            free = in_group & movable.values
            if not free.any():
                break
            weights = x[free]
            if weights.sum() <= 0:
                # All free sectors are at zero: split equally instead
                weights = pd.Series(1.0, index=weights.index)
            x[free] += gap * weights / weights.sum()
            x = x.clip(lo, hi)
    gap = target - x.sum()
    if abs(gap) >= tol:
        print(
            f"Input warning: in {label}, sector TFC could not be matched to the target "
            f"within the bounds (remaining gap {gap:.4f} GJ/capita)."
        )
    return x


def get_target_sector_TFC_share(
    config: dict,
    sector_overwrite_dir: str,
    reference_per_capita_TFC: str,
    reference_sector_TFC_share: str,
    output_file: str,
    TFC_per_capita: str,
):
    """
    Get the target sectoral share in total final consumption for each country,
    accounting for all overwrites.
    The default is to use the referenced historical valuefor each country, unless
    explicitly specified by the user.

    Parameters:
    - sector_overwrite_dir: str - Path to the directory containing the sectoral
        share overwrites for each country.
    - reference_per_capita_TFC: str - Path to the historical values of per capita TFC.
    - reference_sector_TFC_share: str - Path to the sectoral share of the
        reference year.
    - output_file: str - Path to save the output file.
    - TFC_per_capita: str - Path to the target per capita total final consumption data.
    """

    # Get the historical reference values
    reference_df = pd.read_csv(reference_sector_TFC_share, index_col=0)
    countries = reference_df.index.tolist()
    target_df = reference_df.copy()
    # Get all the files in the user folder (no template)
    all_files = glob.glob(os.path.join(sector_overwrite_dir, "*.csv"))
    for file in all_files:
        # Only get the ones with the naming convention; hard-coded
        file_name = (
            file.replace(sector_overwrite_dir, "").replace(".csv", "").replace("\\", "")
        )
        if "sectorShare" in file_name:
            country = file_name.split("_")[-1]
            # Only get the ones where country is within the countries list
            if country in countries:
                country_overwrite = pd.read_csv(file, index_col=0)
                # Check if the value that the user gives is coherent. If not,
                # use the reference values instead
                if "sector_share" in country_overwrite:
                    if np.isclose(country_overwrite["sector_share"].sum(), 1):
                        target_df = target_df.drop(index=country)
                        target_df = pd.concat(
                            [
                                target_df,
                                country_overwrite["sector_share"]
                                .to_frame()
                                .rename(columns={"sector_share": country})
                                .T,
                            ]
                        )
                    else:
                        print("Input error: sector share not adding up to 1.")
                else:
                    print("Input error: sector share not defined in user inputs.")
            elif country == "template":
                continue
            else:
                print("Input error: given country not present in analysed countries.")
    target_df = target_df.sort_index().round(4)

    # IN CASES WHERE HISTORICAL TFC IS NOT USED
    # Cap the residential and commercial/public TFC based on current day highest level of the world
    # But also for countries whose TFC is scaling down, set a minimum level of TFC for residential and commercial/public
    # Get the current TFC per capita for countries
    use_historical_per_capita_TFC = config["historical_per_capita_TFC"]
    if not use_historical_per_capita_TFC:
        TFC_df = pd.read_csv(TFC_per_capita, index_col=0)
        TFC_per_sector = target_df.mul(TFC_df["TFC_per_capita"], axis=0)
        historical_TFC = pd.read_csv(reference_per_capita_TFC, index_col=0)
        hist_TFC_per_sector = reference_df.mul(historical_TFC["TFC_per_capita"], axis=0)
        # Bounds in GJ/capita. Assume 0.9 quantile as cap to avoid outliers (0.9 quantile
        # should be sufficient for decent living) and the median as floor.
        sectors = TFC_per_sector.columns
        lo = pd.Series(0.0, index=sectors)
        hi = pd.Series(np.inf, index=sectors)
        for sector in CAPPED_SECTORS + FLOORED_CAPPED_SECTORS:
            hi[sector] = hist_TFC_per_sector[sector].quantile(0.9)
        for sector in FLOORED_CAPPED_SECTORS:
            lo[sector] = hist_TFC_per_sector[sector].quantile(0.5)
        # Clamp each country's sectors to the bounds and redistribute the difference
        # so that the total stays at the target TFC per capita
        for country in TFC_df.index:
            TFC_per_sector.loc[country] = redistribute(
                TFC_per_sector.loc[country],
                TFC_df.at[country, "TFC_per_capita"],
                lo,
                hi,
                SHORTFALL_GROUPS,
                EXCESS_GROUPS,
                label=country,
            )
        # The sum equals the target, so this only converts back to shares
        TFC_sum = TFC_per_sector.sum(axis=1)
        target_df = TFC_per_sector.div(TFC_sum, axis=0)

    # Output the file
    target_df = target_df.round(4)
    target_df.to_csv(output_file)


if __name__ == "__main__":
    get_target_sector_TFC_share(
        config=snakemake.params.config,
        sector_overwrite_dir=snakemake.input.sector_overwrite_dir,
        reference_per_capita_TFC=snakemake.input.reference_per_capita_TFC,
        reference_sector_TFC_share=snakemake.input.reference_sector_TFC_share,
        output_file=snakemake.output.output_file,
        TFC_per_capita=snakemake.input.TFC_per_capita,
    )
