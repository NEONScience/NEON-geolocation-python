#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import logging
import re
from pathlib import Path

import pandas as pd
from pyproj import CRS, Transformer

from neongeo.helper_mods.api_helpers import baseurl, get_api

logging.basicConfig(level=logging.INFO, format="%(message)s")


def get_loc_properties(loc_list, history=False):
    """Extract location properties from a NEON locations API response."""
    if not history:
        data = loc_list.get("data", {})
        loc_values = {
            key: value
            for key, value in data.items()
            if "ParentUrl" not in key
            and "Child" not in key
            and "Properties" not in key
        }
        properties = data.get("locationProperties", []) or []
    else:
        loc_values = {
            key: value
            for key, value in loc_list.items()
            if "Properties" not in key
        }
        properties = loc_list.get("locationProperties", []) or []

    prop_values = {}
    for prop in properties:
        if isinstance(prop, dict):
            prop_values[prop.get("locationPropertyName")] = prop.get(
                "locationPropertyValue"
            )

    result = dict(loc_values)
    result.update({key: value for key, value in prop_values.items() if key is not None})
    return pd.DataFrame([result])


def get_loc_values(loc_json, history=False):
    """Extract and normalize location data from a NEON locations API response."""
    if not history:
        loc_all = get_loc_properties(loc_json, history=False)
    else:
        data = loc_json.get("data", {})
        history_rows = data.get("locationHistory", []) or []
        if not history_rows:
            loc_all = get_loc_properties(data, history=True)
        else:
            locids = pd.DataFrame(
                [
                    {
                        "locationDescription": data.get("locationDescription"),
                        "locationName": data.get("locationName"),
                        "domainCode": data.get("domainCode"),
                        "siteCode": data.get("siteCode"),
                    }
                    for _ in history_rows
                ]
            )
            history_frames = [
                get_loc_properties(row, history=True) for row in history_rows
            ]
            loc_temp = pd.concat(history_frames, ignore_index=True)
            loc_all = pd.concat([locids, loc_temp], axis=1)

            properties = data.get("locationProperties", []) or []
            if properties:
                loc_props = {
                    prop.get("locationPropertyName"): prop.get(
                        "locationPropertyValue"
                    )
                    for prop in properties
                    if isinstance(prop, dict)
                }
                loc_all = loc_all.assign(**loc_props)

    loc_all = loc_all.copy()
    name_map = {
        "locationName": "namedLocation",
        "siteCode": "siteID",
        "domainCode": "domainID",
        "locationUtmEasting": "easting",
        "locationUtmNorthing": "northing",
        "locationElevation": "elevation",
        "locationDecimalLatitude": "decimalLatitude",
        "locationDecimalLongitude": "decimalLongitude",
        "locationUtmHemisphere": "utmHemisphere",
        "locationUtmZone": "utmZoneNumber",
        "current": "locationCurrent",
    }
    loc_all = loc_all.rename(columns=name_map)

    property_map = {
        "Value for UTM Zone": "utmZone",
        "Value.for.UTM.Zone": "utmZone",
        "Value for Coordinate uncertainty": "namedLocationCoordUncertainty",
        "Value.for.Coordinate.uncertainty": "namedLocationCoordUncertainty",
        "Value for Elevation uncertainty": "namedLocationElevUncertainty",
        "Value.for.Elevation.uncertainty": "namedLocationElevUncertainty",
        "Value for Plot dimensions": "plotDimensions",
        "Value.for.Plot.dimensions": "plotDimensions",
        "Value for Plot type": "plotType",
        "Value.for.Plot.type": "plotType",
        "Value for Plot subtype": "subtype",
        "Value.for.Plot.subtype": "subtype",
        "Value for Plot size": "plotSize",
        "Value.for.Plot.size": "plotSize",
    }
    loc_all = loc_all.rename(columns=property_map)
    loc_all.columns = [
        re.sub(r"^offsetLocation", "referenceLocation", column)
        for column in loc_all.columns
    ]

    core_names = [
        "namedLocation",
        "locationDescription",
        "domainID",
        "siteID",
        "locationCurrent",
        "locationStartDate",
        "locationEndDate",
        "decimalLatitude",
        "decimalLongitude",
        "elevation",
        "easting",
        "northing",
        "utmZone",
        "namedLocationCoordUncertainty",
        "namedLocationElevUncertainty",
    ]
    core_used = [column for column in core_names if column in loc_all.columns]
    remaining = [column for column in loc_all.columns if column not in core_used]
    return loc_all.loc[:, core_used + remaining]


def get_loc_children(named_location, history=False, token=None):
    """Find a named location and all of its descendant named locations."""
    url = f"{baseurl}locations/{named_location}"
    if history:
        url += "?history=true"
    response = get_api(url, token=token)
    if response is None:
        return pd.DataFrame()

    payload = response.json()
    if payload.get("error") or payload.get("doc"):
        return pd.DataFrame()
    data = payload.get("data", {})
    current = get_loc_values(payload, history=history)
    children = data.get("locationChildren", []) or []
    if not children:
        return current

    frames = [current]
    for child in children:
        child_name = (
            child.get("locationName")
            if isinstance(child, dict)
            else str(child)
        )
        if child_name:
            frames.append(
                get_loc_children(child_name, history=history, token=token)
            )
    return pd.concat([frame for frame in frames if not frame.empty], ignore_index=True)


def get_loc_by_name(
    data,
    loc_col="namedLocation",
    loc_only=False,
    history=True,
    token=None,
):
    """Get geolocation data for named locations from the NEON locations API."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    if not loc_only and history and "uid" not in frame.columns:
        raise ValueError(
            "Data table does not include uid column. uid is required to resolve location histories."
        )
    if loc_col not in frame.columns:
        raise ValueError(f"Data table does not include {loc_col} column.")

    frames = []
    for name in pd.unique(frame[loc_col].dropna()):
        suffix = "?history=true" if history else ""
        response = get_api(
            f"{baseurl}locations/{name}{suffix}",
            token=token,
        )
        if response is None:
            continue
        payload = response.json()
        if payload.get("error") or payload.get("doc"):
            logging.info("The following namedLocation was not found: %s", name)
            continue
        location = get_loc_values(payload, history=history)
        if not location.empty:
            frames.append(location)

    if not frames:
        raise ValueError("None of the input named locations were found.")

    plot_info = pd.concat(frames, ignore_index=True, sort=False)
    if loc_only:
        return plot_info

    frame = frame.copy()
    frame["_row_index"] = range(len(frame))
    output = frame.merge(
        plot_info,
        how="left",
        left_on=loc_col,
        right_on="namedLocation",
        sort=False,
        suffixes=("", "_location"),
    )
    output = output.sort_values("_row_index").drop(columns=["_row_index"])
    if history and "locationCurrent" in output.columns:
        if (
            output["locationCurrent"]
            .fillna("")
            .astype(str)
            .str.upper()
            .isin(["FALSE"])
            .any()
        ):
            date_fields = [
                field
                for field in ("collectDate", "endDate", "date", "startDate")
                if field in output.columns
            ]
            if date_fields:
                output = find_date_match(
                    output,
                    loc_col="namedLocation",
                    rec_date=date_fields[0],
                )
    return output


def find_date_match(data, loc_col, rec_date):
    """Choose the location-history row active on each collection date."""
    frame = data.copy()
    if "uid" not in frame.columns:
        raise ValueError(
            "Data file does not include uid column. Cannot determine location history."
        )

    if loc_col not in frame.columns:
        loc_col = "namedLocation"
    if rec_date not in frame.columns:
        logging.info(
            "Valid dates could not be identified in data table. Spatial data returned match most recent valid date."
        )
        rec_date = None

    result = []
    for uid, subgroup in frame.groupby("uid", sort=False, dropna=False):
        subgroup = subgroup.copy()
        if len(subgroup) == 1:
            result.append(subgroup)
            continue

        if rec_date is None:
            valid = subgroup.copy()
            valid_start = pd.to_datetime(
                valid["locationStartDate"], utc=True, errors="coerce"
            )
            if valid_start.notna().any():
                valid = valid.loc[
                    valid_start == valid_start.max()
                ]
            result.append(valid.iloc[[0]])
            continue

        record_dates = pd.to_datetime(
            subgroup[rec_date], utc=True, errors="coerce"
        )
        start_dates = pd.to_datetime(
            subgroup["locationStartDate"], utc=True, errors="coerce"
        )
        end_dates = pd.to_datetime(
            subgroup["locationEndDate"], utc=True, errors="coerce"
        )
        unique_dates = record_dates.dropna().unique()
        record_date = (
            pd.Timestamp(unique_dates[0]) if len(unique_dates) == 1 else pd.NaT
        )

        if pd.isna(record_date):
            logging.info(
                "Valid dates could not be identified for location %s.",
                subgroup[loc_col].iloc[0] if loc_col in subgroup else "",
            )
            valid = subgroup.copy()
            valid_start = pd.to_datetime(
                valid["locationStartDate"], utc=True, errors="coerce"
            )
            if valid_start.notna().any():
                valid = valid.loc[
                    valid_start == valid_start.max()
                ]
            result.append(valid.iloc[[0]])
        else:
            matched = (
                (start_dates <= record_date)
                & (end_dates.isna() | (end_dates > record_date))
            )
            if matched.any():
                result.append(subgroup.loc[matched].iloc[[0]])
            else:
                logging.info(
                    "Date is outside the valid date range for location %s. "
                    "Spatial data returned match most recent valid date.",
                    subgroup[loc_col].iloc[0] if loc_col in subgroup else "",
                )
                valid_start = pd.to_datetime(
                    subgroup["locationStartDate"], utc=True, errors="coerce"
                )
                valid = subgroup.loc[
                    valid_start == valid_start.max()
                ]
                result.append(valid.iloc[[0]])

    return pd.concat(result, ignore_index=True) if result else frame.iloc[0:0]


def calc_lat_long_by_zone(easting, northing, utm_zone):
    """Convert UTM coordinates in one northern UTM zone to latitude/longitude."""
    if len(easting) != len(northing):
        raise ValueError("Variables must be the same length.")
    if "-" in str(utm_zone) or str(utm_zone).upper().endswith("S"):
        raise ValueError("This function only defined for Northern Hemisphere locations")
    zone_number = re.sub(r"\D", "", str(utm_zone))
    if not zone_number:
        raise ValueError("utm_zone must include a UTM zone number.")
    transformer = Transformer.from_crs(
        CRS(f"+proj=utm +zone={zone_number} +datum=WGS84"),
        CRS("+proj=longlat +datum=WGS84"),
        always_xy=True,
    )
    values = pd.to_numeric(pd.Series(easting), errors="coerce")
    north_values = pd.to_numeric(pd.Series(northing), errors="coerce")
    longitude, latitude = transformer.transform(
        values.to_numpy(), north_values.to_numpy()
    )
    return pd.DataFrame(
        {"decimalLatitude": latitude, "decimalLongitude": longitude}
    )


def calc_lat_long(easting, northing, utm_zone):
    """Convert UTM coordinates, allowing multiple UTM zones."""
    east = pd.Series(easting)
    north = pd.Series(northing)
    zones = pd.Series(utm_zone)
    if not (len(east) == len(north) == len(zones)):
        raise ValueError("Variables must be the same length.")
    output = pd.DataFrame(
        {
            "decimalLatitude": pd.NA,
            "decimalLongitude": pd.NA,
        }
    , index=range(len(east)))
    for zone in pd.unique(zones.dropna()):
        indices = zones.index[zones == zone]
        converted = calc_lat_long_by_zone(
            east.loc[indices].to_numpy(),
            north.loc[indices].to_numpy(),
            zone,
        )
        output.loc[indices, "decimalLatitude"] = converted[
            "decimalLatitude"
        ].to_numpy()
        output.loc[indices, "decimalLongitude"] = converted[
            "decimalLongitude"
        ].to_numpy()
    return output


def calc_east_north_by_zone(latitude, longitude, utm_zone):
    """Convert latitude/longitude in one northern UTM zone to UTM."""
    if len(latitude) != len(longitude):
        raise ValueError("Variables must be the same length.")
    if "-" in str(utm_zone) or str(utm_zone).upper().endswith("S"):
        raise ValueError("This function only defined for Northern Hemisphere locations")
    zone_number = re.sub(r"\D", "", str(utm_zone))
    if not zone_number:
        raise ValueError("utm_zone must include a UTM zone number.")
    transformer = Transformer.from_crs(
        CRS("+proj=longlat +datum=WGS84"),
        CRS(f"+proj=utm +zone={zone_number} +datum=WGS84"),
        always_xy=True,
    )
    lat_values = pd.to_numeric(pd.Series(latitude), errors="coerce")
    lon_values = pd.to_numeric(pd.Series(longitude), errors="coerce")
    easting, northing = transformer.transform(
        lon_values.to_numpy(), lat_values.to_numpy()
    )
    return pd.DataFrame({"easting": easting, "northing": northing})


def calc_east_north(latitude, longitude, utm_zone):
    """Convert latitude/longitude to UTM, allowing multiple UTM zones."""
    lat = pd.Series(latitude)
    lon = pd.Series(longitude)
    zones = pd.Series(utm_zone)
    if not (len(lat) == len(lon) == len(zones)):
        raise ValueError("Variables must be the same length.")
    output = pd.DataFrame(
        {"easting": pd.NA, "northing": pd.NA}, index=range(len(lat))
    )
    for zone in pd.unique(zones.dropna()):
        indices = zones.index[zones == zone]
        converted = calc_east_north_by_zone(
            lat.loc[indices].to_numpy(),
            lon.loc[indices].to_numpy(),
            zone,
        )
        output.loc[indices, "easting"] = converted["easting"].to_numpy()
        output.loc[indices, "northing"] = converted["northing"].to_numpy()
    return output


def convert_blan(data, easting="easting", northing="northing"):
    """Convert BLAN/LEWI UTM coordinates from 18N to 17N."""
    frame = data.copy()
    if not {easting, northing}.issubset(frame.columns):
        raise ValueError(
            "Input data frame must include easting and northing columns."
        )
    frame[easting] = pd.to_numeric(frame[easting], errors="coerce")
    frame[northing] = pd.to_numeric(frame[northing], errors="coerce")

    if "siteID" not in frame.columns:
        logging.warning(
            "siteID column not found. All easting and northing values will be converted."
        )
        subset = frame
        others = frame.iloc[0:0]
    else:
        subset = frame.loc[frame["siteID"].isin(["BLAN", "LEWI"])].copy()
        others = frame.loc[~frame["siteID"].isin(["BLAN", "LEWI"])].copy()
        if subset.empty:
            raise ValueError(
                "siteID column does not include BLAN or LEWI. "
                "This function is only used for those two sites."
            )

    convert_mask = subset[easting] <= 250000
    if not convert_mask.any():
        logging.info("No coordinates found in 18N. No conversions made.")
        return frame

    already_17 = subset.loc[~convert_mask].copy()
    zone18 = subset.loc[convert_mask].copy()
    transformer = Transformer.from_crs(
        CRS("+proj=utm +zone=18 +datum=WGS84"),
        CRS("+proj=utm +zone=17 +datum=WGS84"),
        always_xy=True,
    )
    east, north = transformer.transform(
        zone18[easting].to_numpy(), zone18[northing].to_numpy()
    )
    zone18[easting] = east
    zone18[northing] = north
    if "utmZone" in zone18.columns:
        zone18["utmZone"] = zone18["utmZone"].astype(str).str.replace(
            "18", "17", regex=False
        )

    frame["_blan_original_row"] = range(len(frame))
    subset_original = subset.assign(
        **{"_blan_original_row": frame.loc[subset.index, "_blan_original_row"]}
    )
    already_17 = already_17.assign(
        **{"_blan_original_row": frame.loc[already_17.index, "_blan_original_row"]}
    )
    zone18 = zone18.assign(
        **{"_blan_original_row": frame.loc[zone18.index, "_blan_original_row"]}
    )
    others = others.assign(
        **{"_blan_original_row": frame.loc[others.index, "_blan_original_row"]}
    )
    result = pd.concat([already_17, zone18, others], ignore_index=True)
    result = result.sort_values("_blan_original_row").drop(
        columns=["_blan_original_row"]
    )
    frame = frame.drop(columns=["_blan_original_row"])
    return result


def get_loc_clip(data, data_prod, token=None):
    """Calculate clip-strip locations for litter, herbaceous, CFC, and root data."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    required = {"namedLocation", "subplotID"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(
            f"Data table does not include required columns: {', '.join(sorted(missing))}"
        )

    frame["_rowid"] = range(len(frame))
    frame["points"] = (
        frame["namedLocation"].astype(str)
        + "."
        + frame["subplotID"].astype(str).str[:2]
    )
    frame.loc[frame["subplotID"].isna(), "points"] = pd.NA

    if data_prod == "cfc_fieldData" and "clipID" in frame.columns:
        frame_no_clip = frame.loc[
            frame["clipID"].isna() | frame["clipID"].astype(str).eq("")
        ].copy()
        frame = frame.loc[
            frame["clipID"].notna() & ~frame["clipID"].astype(str).eq("")
        ].copy()
        if frame.empty:
            logging.info(
                "Data table does not include any clip strips. "
                "Use the vst_mappingandtagging table to calculate locations."
            )
            return None
    else:
        frame_no_clip = frame.iloc[0:0]

    sampling_na = frame.loc[frame["subplotID"].isna()].copy()
    sampling = frame.loc[frame["subplotID"].notna()].copy()
    subplot_all = get_loc_by_name(
        sampling,
        loc_col="points",
        loc_only=True,
        history=True,
        token=token,
    )

    relevant = [
        "namedLocation",
        "utmZone",
        "northing",
        "easting",
        "namedLocationCoordUncertainty",
        "decimalLatitude",
        "decimalLongitude",
        "elevation",
        "namedLocationElevUncertainty",
        "locationCurrent",
        "locationStartDate",
        "locationEndDate",
    ]
    relevant = [column for column in relevant if column in subplot_all.columns]
    subplot_merg = subplot_all.loc[:, relevant].copy()
    subplot_merg = subplot_merg.rename(
        columns={
            "namedLocation": "points",
            "northing": "adjNorthing",
            "easting": "adjEasting",
            "namedLocationCoordUncertainty": "adjCoordinateUncertainty",
            "decimalLatitude": "adjDecimalLatitude",
            "decimalLongitude": "adjDecimalLongitude",
            "elevation": "adjElevation",
            "namedLocationElevUncertainty": "adjElevationUncertainty",
        }
    )
    subplot_loc = sampling.merge(
        subplot_merg, how="left", on="points", sort=False
    )
    subplot_loc = pd.concat([subplot_loc, sampling_na], ignore_index=True)

    rec_date = "date" if data_prod == "ltr_pertrap" else "collectDate"
    if "locationCurrent" in subplot_loc.columns:
        if (
            subplot_loc["locationCurrent"]
            .fillna("")
            .astype(str)
            .str.upper()
            .eq("FALSE")
            .any()
            and rec_date in subplot_loc.columns
        ):
            subplot_loc = find_date_match(
                subplot_loc,
                loc_col="points",
                rec_date=rec_date,
            )
    subplot_loc = subplot_loc.sort_values("_rowid")

    if data_prod == "ltr_pertrap" and "trapID" in frame.columns:
        subplot_loc["cellID"] = frame.reindex(subplot_loc.index)["trapID"]
        cell_id = subplot_loc["trapID"] if "trapID" in subplot_loc else subplot_loc["cellID"]
    else:
        clip_column = "clipID" if "clipID" in frame.columns else None
        cell_id = frame[clip_column] if clip_column else pd.Series(
            pd.NA, index=frame.index
        )
        if len(subplot_loc) == len(cell_id):
            subplot_loc["cellID"] = cell_id.to_numpy()

    def final_digits(value):
        if pd.isna(value):
            return pd.NA
        match = re.search(r"(\d{1,3})$", str(value))
        return int(match.group(1)) if match else pd.NA

    subplot_loc["cellNum"] = subplot_loc["cellID"].map(final_digits)

    resource_path = Path(__file__).resolve().parent / "__resources__" / "clip_cell.csv"
    try:
        clip_cells = pd.read_csv(resource_path)
    except FileNotFoundError:
        clip_cells = pd.DataFrame(
            columns=["clipCellNumber", "subplotID", "pointID", "offsetEasting", "offsetNorthing"]
        )

    east_offsets = []
    north_offsets = []
    for _, row in subplot_loc.iterrows():
        subplot_id = row.get("subplotID")
        cell_num = row.get("cellNum")
        if pd.isna(subplot_id) or pd.isna(cell_num):
            east_offsets.append(pd.NA)
            north_offsets.append(pd.NA)
            continue
        if "_400" in str(subplot_id):
            match = clip_cells[
                (clip_cells["clipCellNumber"] == cell_num)
                & (clip_cells["subplotID"] == subplot_id)
            ]
        else:
            match = clip_cells[
                (clip_cells["clipCellNumber"] == cell_num)
                & (clip_cells["pointID"].astype(str) == str(subplot_id))
            ]
        if match.empty:
            east_offsets.append(pd.NA)
            north_offsets.append(pd.NA)
        else:
            east_offsets.append(match.iloc[0]["offsetEasting"])
            north_offsets.append(match.iloc[0]["offsetNorthing"])

    subplot_loc["eastOff"] = east_offsets
    subplot_loc["northOff"] = north_offsets
    subplot_loc["adjEasting"] = (
        pd.to_numeric(subplot_loc["adjEasting"], errors="coerce")
        + pd.to_numeric(subplot_loc["eastOff"], errors="coerce")
    )
    subplot_loc["adjNorthing"] = (
        pd.to_numeric(subplot_loc["adjNorthing"], errors="coerce")
        + pd.to_numeric(subplot_loc["northOff"], errors="coerce")
    )
    if "adjCoordinateUncertainty" in subplot_loc:
        subplot_loc["adjCoordinateUncertainty"] = (
            pd.to_numeric(
                subplot_loc["adjCoordinateUncertainty"], errors="coerce"
            )
            + 1
        )

    if "adjEasting" in subplot_loc and "adjNorthing" in subplot_loc:
        latlong = calc_lat_long(
            subplot_loc["adjEasting"],
            subplot_loc["adjNorthing"],
            subplot_loc["utmZone"] if "utmZone" in subplot_loc else [""] * len(subplot_loc),
        )
        subplot_loc["adjDecimalLatitude"] = latlong["decimalLatitude"]
        subplot_loc["adjDecimalLongitude"] = latlong["decimalLongitude"]

    if not frame_no_clip.empty:
        subplot_loc = pd.concat([subplot_loc, frame_no_clip], ignore_index=True)
    return subplot_loc.sort_values("_rowid").drop(
        columns=["_rowid", "cellID"], errors="ignore"
    )


def get_loc_sls(data, token=None):
    """Calculate precise soil-core locations."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    if "namedLocation" not in frame.columns:
        raise ValueError("Data table does not include namedLocation column.")
    frame["_rowid"] = range(len(frame))
    plot_all = get_loc_by_name(
        frame,
        loc_col="namedLocation",
        loc_only=True,
        history=True,
        token=token,
    )
    relevant = [
        "namedLocation",
        "utmZone",
        "northing",
        "easting",
        "namedLocationCoordUncertainty",
        "decimalLatitude",
        "decimalLongitude",
        "elevation",
        "namedLocationElevUncertainty",
        "locationCurrent",
        "locationStartDate",
        "locationEndDate",
    ]
    relevant = [column for column in relevant if column in plot_all.columns]
    plot_merg = plot_all.loc[:, relevant].rename(
        columns={
            "northing": "adjNorthing",
            "easting": "adjEasting",
            "namedLocationCoordUncertainty": "adjCoordinateUncertainty",
            "decimalLatitude": "adjDecimalLatitude",
            "decimalLongitude": "adjDecimalLongitude",
            "elevation": "adjElevation",
            "namedLocationElevUncertainty": "adjElevationUncertainty",
        }
    )
    plot_loc = frame.merge(
        plot_merg, how="left", on="namedLocation", sort=False
    )
    if "locationCurrent" in plot_loc.columns:
        if (
            plot_loc["locationCurrent"]
            .fillna("")
            .astype(str)
            .str.upper()
            .eq("FALSE")
            .any()
            and "collectDate" in plot_loc.columns
        ):
            plot_loc = find_date_match(
                plot_loc,
                loc_col="namedLocation",
                rec_date="collectDate",
            )
    plot_loc = plot_loc.sort_values("_rowid")
    required_offsets = {"coreCoordinateX", "coreCoordinateY"}
    missing = required_offsets.difference(plot_loc.columns)
    if missing:
        raise ValueError(
            f"Data table does not include required columns: {', '.join(sorted(missing))}"
        )
    plot_loc["adjEasting"] = (
        pd.to_numeric(plot_loc["adjEasting"], errors="coerce")
        - 20
        + pd.to_numeric(plot_loc["coreCoordinateX"], errors="coerce")
    )
    plot_loc["adjNorthing"] = (
        pd.to_numeric(plot_loc["adjNorthing"], errors="coerce")
        - 20
        + pd.to_numeric(plot_loc["coreCoordinateY"], errors="coerce")
    )
    plot_loc["adjCoordinateUncertainty"] = 0.5
    latlong = calc_lat_long(
        plot_loc["adjEasting"],
        plot_loc["adjNorthing"],
        plot_loc["utmZone"] if "utmZone" in plot_loc else [""] * len(plot_loc),
    )
    plot_loc["adjDecimalLatitude"] = latlong["decimalLatitude"]
    plot_loc["adjDecimalLongitude"] = latlong["decimalLongitude"]
    return plot_loc.sort_values("_rowid").drop(columns=["_rowid"])


def get_loc_tos(
    data,
    data_prod,
    convert_blan_to_17=False,
    token=None,
    convertBLAN=None,
):
    """Calculate more precise geolocations for supported NEON TOS tables."""
    if convertBLAN is not None:
        convert_blan_to_17 = convertBLAN
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    if data_prod in ("mos_trapping", "tck_fielddata"):
        logging.info(
            "Plot-level location and uncertainty provided in downloaded data are accurate."
        )
        return None
    if "uid" not in frame.columns:
        raise ValueError(
            "Data file does not include uid column. uid is required to determine location histories."
        )

    if data_prod in (
        "ltr_pertrap",
        "hbp_perbout",
        "cfc_fieldData",
        "bbc_percore",
    ):
        output = get_loc_clip(frame, data_prod=data_prod, token=token)
    elif data_prod == "sls_soilCoreCollection":
        output = get_loc_sls(frame, token=token)
    else:
        logging.info(
            "This function has not been configured for data product table %s",
            data_prod,
        )
        return None

    if (
        output is not None
        and convert_blan_to_17
        and {"siteID", "adjEasting", "adjNorthing"}.issubset(output.columns)
        and output["siteID"].isin(["BLAN", "LEWI"]).any()
    ):
        try:
            output = convert_blan(
                output, easting="adjEasting", northing="adjNorthing"
            )
            logging.info(
                "adjEasting and adjNorthing at BLAN/LEWI locations in 18N "
                "have been converted to 17N."
            )
        except Exception as error:
            logging.info(
                "BLAN/LEWI location conversion failed, adjEasting and "
                "adjNorthing are in original UTM zones."
            )
    return output


# Compatibility aliases matching the R function names.
getLocTOS = get_loc_tos
getLocByName = get_loc_by_name
getLocProperties = get_loc_properties
getLocValues = get_loc_values
getLocChildren = get_loc_children
findDateMatch = find_date_match
calcLatLong = calc_lat_long
calcLatLongByZone = calc_lat_long_by_zone
calcEastNorth = calc_east_north
calcEastNorthByZone = calc_east_north_by_zone
convertBLAN = convert_blan
getLocClip = get_loc_clip
getLocSLS = get_loc_sls

