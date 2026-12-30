#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import logging
import re
import math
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
        "Value for Subplot size": "subplotSize",
        "Value.for.Subplot.size": "subplotSize",
        "Value for Point ID": "locationPointID",
        "Value.for.Point.ID": "locationPointID",
        "Value for Alpha orientation": "alphaOrientation",
        "Value.for.Alpha.orientation": "alphaOrientation",
        "Value for Beta orientation": "betaOrientation",
        "Value.for.Beta.orientation": "betaOrientation",
        "Value for Gamma orientation": "gammaOrientation",
        "Value.for.Gamma.orientation": "gammaOrientation",
        "Value for X offset": "xOffset",
        "Value.for.X.offset": "xOffset",
        "Value for Y offset": "yOffset",
        "Value.for.Y.offset": "yOffset",
        "Value for Z offset": "zOffset",
        "Value.for.Z.offset": "zOffset",
        "Value for Reference Point Position": "referencePointPosition",
        "Value.for.Reference.Point.Position": "referencePointPosition",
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


def _location_columns_for_merge(locations):
    """Select and rename the standard location columns for calculation modules."""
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
    relevant = [column for column in relevant if column in locations.columns]
    return locations.loc[:, relevant].rename(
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


def _location_history_present(frame):
    if "locationCurrent" not in frame.columns:
        return False
    return (
        frame["locationCurrent"]
        .fillna("")
        .astype(str)
        .str.upper()
        .eq("FALSE")
        .any()
    )


def get_loc_bet(data, token=None):
    """Calculate precise ground-beetle trap locations."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    required = {"namedLocation", "trapID"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(
            f"Data table does not include required columns: {', '.join(sorted(missing))}"
        )
    frame["_rowid"] = range(len(frame))
    frame["traps"] = frame["namedLocation"].astype(str) + "." + frame["trapID"].astype(str)
    locations = get_loc_by_name(
        frame, loc_col="traps", loc_only=True, history=True, token=token
    )
    merged_locations = _location_columns_for_merge(locations).rename(
        columns={"namedLocation": "traps"}
    )
    output = frame.merge(merged_locations, how="left", on="traps")
    if _location_history_present(output) and "collectDate" in output:
        output = find_date_match(output, loc_col="traps", rec_date="collectDate")
    if "adjCoordinateUncertainty" in output:
        output["adjCoordinateUncertainty"] = (
            pd.to_numeric(output["adjCoordinateUncertainty"], errors="coerce") + 2
        )
    if "adjElevationUncertainty" in output:
        output["adjElevationUncertainty"] = (
            pd.to_numeric(output["adjElevationUncertainty"], errors="coerce") + 1
        )
    return output.sort_values("_rowid").drop(columns=["_rowid"])


def get_loc_brd(data, data_prod, token=None):
    """Calculate precise bird-point locations."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    if "pointID" not in frame.columns:
        raise ValueError("Input table is missing pointID field.")
    frame["_rowid"] = range(len(frame))
    frame["points"] = (
        frame["namedLocation"].astype(str) + "." + frame["pointID"].astype(str)
    )
    if data_prod == "brd_countdata" and "pointCountMinute" in frame:
        mask = frame["pointCountMinute"].eq(88)
        frame.loc[mask, "points"] = frame.loc[mask, "namedLocation"].astype(str).str[:4]

    locations = get_loc_by_name(
        frame, loc_col="points", loc_only=True, history=True, token=token
    )
    locations = locations.rename(columns={"namedLocation": "points"}).copy()
    additional = pd.Series(pd.NA, index=locations.index, dtype="object")
    additional[locations["points"].astype(str).str.endswith(".21")] = 0
    additional[locations["points"].astype(str).str.endswith(".B2")] = 0
    locations["additionalUncertainty"] = additional
    locations["adjCoordinateUncertainty"] = pd.to_numeric(
        locations.get("namedLocationCoordUncertainty"), errors="coerce"
    ) + pd.to_numeric(locations["additionalUncertainty"], errors="coerce")
    not_monumented = ~locations["points"].astype(str).str.endswith(
        (".21", ".B2")
    )
    locations.loc[not_monumented, "adjCoordinateUncertainty"] = 15
    site_only = locations["points"].astype(str).str.len().eq(4)
    locations.loc[site_only, "adjCoordinateUncertainty"] = pd.NA
    locations.loc[site_only, "namedLocationElevUncertainty"] = pd.NA

    relevant = [
        "points",
        "utmZone",
        "northing",
        "easting",
        "adjCoordinateUncertainty",
        "decimalLatitude",
        "decimalLongitude",
        "elevation",
        "namedLocationElevUncertainty",
        "locationCurrent",
        "locationStartDate",
        "locationEndDate",
    ]
    relevant = [column for column in relevant if column in locations.columns]
    point_return = locations.loc[:, relevant].rename(
        columns={
            "northing": "adjNorthing",
            "easting": "adjEasting",
            "decimalLatitude": "adjDecimalLatitude",
            "decimalLongitude": "adjDecimalLongitude",
            "elevation": "adjElevation",
            "namedLocationElevUncertainty": "adjElevationUncertainty",
        }
    )
    output = frame.merge(point_return, how="left", on="points")
    if _location_history_present(output) and "startDate" in output:
        output = find_date_match(output, loc_col="points", rec_date="startDate")
    return output.sort_values("_rowid").drop(columns=["_rowid"])


def get_loc_cdw(data, token=None):
    """Calculate precise coarse-downed-wood locations."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    frame["_rowid"] = range(len(frame))
    unmapped = frame.loc[
        frame["logDistance"].isna() | frame["lidsAzimuth"].isna()
    ].copy()
    mapped = frame.loc[
        frame["logDistance"].notna() & frame["lidsAzimuth"].notna()
    ].copy()
    if mapped.empty:
        return frame

    locations = get_loc_by_name(
        mapped, loc_col="namedLocation", loc_only=True, history=True, token=token
    )
    output = mapped.merge(
        _location_columns_for_merge(locations),
        how="left",
        on="namedLocation",
    )
    if _location_history_present(output) and "date" in output:
        output = find_date_match(output, loc_col="namedLocation", rec_date="date")
    distance = pd.to_numeric(output["logDistance"], errors="coerce") + 3
    azimuth = pd.to_numeric(output["lidsAzimuth"], errors="coerce") * 3.141592653589793 / 180
    output["adjEasting"] = pd.to_numeric(output["adjEasting"], errors="coerce") + distance * [
        math.sin(value) for value in azimuth
    ]
    output["adjNorthing"] = pd.to_numeric(output["adjNorthing"], errors="coerce") + distance * [
        math.cos(value) for value in azimuth
    ]
    for column in ("adjCoordinateUncertainty", "adjElevationUncertainty"):
        if column in output:
            output[column] = pd.to_numeric(output[column], errors="coerce") + 1
    if {"adjEasting", "adjNorthing", "utmZone"}.issubset(output):
        latlong = calc_lat_long(
            output["adjEasting"], output["adjNorthing"], output["utmZone"]
        )
        output["adjDecimalLatitude"] = latlong["decimalLatitude"]
        output["adjDecimalLongitude"] = latlong["decimalLongitude"]
    result = pd.concat([output, unmapped], ignore_index=True)
    return result.sort_values("_rowid").drop(columns=["_rowid"])


def get_loc_dhp(data, token=None):
    """Calculate precise digital-hemispherical-photo locations."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    frame["_rowid"] = range(len(frame))
    locations = get_loc_by_name(
        frame, loc_col="namedLocation", loc_only=True, history=True, token=token
    )
    output = frame.merge(
        _location_columns_for_merge(locations),
        how="left",
        on="namedLocation",
    )
    if _location_history_present(output) and "endDate" in output:
        output = find_date_match(output, loc_col="namedLocation", rec_date="endDate")
    offsets = pd.read_csv(Path(__file__).resolve().parent / "__resources__" / "dhp_offsets.csv")
    offset_map = offsets.set_index("pointID").to_dict("index")
    east_offsets = []
    north_offsets = []
    for point_id in output.get("pointID", []):
        offset = offset_map.get(point_id, {})
        east_offsets.append(offset.get("eastOff"))
        north_offsets.append(offset.get("northOff"))
    output["adjEasting"] = pd.to_numeric(output["adjEasting"], errors="coerce").to_numpy() + pd.to_numeric(
        pd.Series(east_offsets), errors="coerce"
    ).to_numpy()
    output["adjNorthing"] = pd.to_numeric(output["adjNorthing"], errors="coerce").to_numpy() + pd.to_numeric(
        pd.Series(north_offsets), errors="coerce"
    ).to_numpy()
    latlong = calc_lat_long(
        output["adjEasting"], output["adjNorthing"], output.get("utmZone", [])
    )
    output["adjDecimalLatitude"] = latlong["decimalLatitude"]
    output["adjDecimalLongitude"] = latlong["decimalLongitude"]
    for column, increment in (
        ("adjCoordinateUncertainty", 2),
        ("adjElevationUncertainty", 2),
    ):
        if column in output:
            output[column] = pd.to_numeric(output[column], errors="coerce") + increment
    return output.sort_values("_rowid").drop(columns=["_rowid"])


def get_loc_div(data, token=None):
    """Calculate precise plant-presence and cover subplot locations."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    required = {"namedLocation", "subplotID"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(
            f"Data table does not include required columns: {', '.join(sorted(missing))}"
        )
    frame["_rowid"] = range(len(frame))
    frame["subplots"] = (
        frame["namedLocation"].astype(str) + "." + frame["subplotID"].astype(str)
    )
    locations = get_loc_by_name(
        frame, loc_col="subplots", loc_only=True, history=True, token=token
    )
    locations = locations.rename(columns={"namedLocation": "subplots"}).copy()
    locations["adjCoordinateUncertainty"] = pd.to_numeric(
        locations.get("namedLocationCoordUncertainty"), errors="coerce"
    )
    subplot_text = locations["subplots"].astype(str)
    locations.loc[subplot_text.str.endswith(".1"), "adjCoordinateUncertainty"] += 0.25
    locations.loc[subplot_text.str.endswith(".10"), "adjCoordinateUncertainty"] += 0.1
    centroid_100 = ~subplot_text.str.endswith((".1", ".10"))
    locations.loc[centroid_100, "adjCoordinateUncertainty"] += 2
    for source, target in (
        ("northing", "adjNorthing"),
        ("easting", "adjEasting"),
        ("decimalLatitude", "adjDecimalLatitude"),
        ("decimalLongitude", "adjDecimalLongitude"),
        ("elevation", "adjElevation"),
        ("namedLocationElevUncertainty", "adjElevationUncertainty"),
    ):
        if source in locations:
            locations[target] = locations[source]
    relevant = [
        "subplots",
        "utmZone",
        "adjNorthing",
        "adjEasting",
        "adjCoordinateUncertainty",
        "adjDecimalLatitude",
        "adjDecimalLongitude",
        "adjElevation",
        "adjElevationUncertainty",
        "locationCurrent",
        "locationStartDate",
        "locationEndDate",
    ]
    relevant = [column for column in relevant if column in locations]
    output = frame.merge(locations.loc[:, relevant], how="left", on="subplots")
    if _location_history_present(output) and "endDate" in output:
        output = find_date_match(output, loc_col="subplots", rec_date="endDate")
    return output.sort_values("_rowid").drop(columns=["_rowid"])


def get_loc_mam(data, token=None):
    """Calculate precise small-mammal-trap locations."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    required = {"namedLocation", "trapCoordinate"}
    missing = required.difference(frame.columns)
    if missing:
        raise ValueError(
            f"Data table does not include required columns: {', '.join(sorted(missing))}"
        )
    frame["_rowid"] = range(len(frame))
    frame["points"] = (
        frame["namedLocation"].astype(str)
        + "."
        + frame["trapCoordinate"].astype(str)
    )
    data_x = frame.loc[frame["points"].astype(str).str.contains("X", regex=False)].copy()
    data_mapped = frame.loc[
        ~frame["points"].astype(str).str.contains("X", regex=False)
    ].copy()
    if data_mapped.empty:
        return frame.sort_values("_rowid").drop(columns=["_rowid"])

    locations = get_loc_by_name(
        data_mapped,
        loc_col="points",
        loc_only=True,
        history=True,
        token=token,
    )
    locations = locations.rename(columns={"namedLocation": "points"}).copy()
    locations["adjCoordinateUncertainty"] = pd.to_numeric(
        locations.get("namedLocationCoordUncertainty"), errors="coerce"
    )
    locations["plotID"] = locations["points"].astype(str).str[:8]
    maximum = locations.groupby("plotID", dropna=False)[
        "adjCoordinateUncertainty"
    ].max()
    locations["maxUncertainty"] = locations["plotID"].map(maximum)
    locations["tot_unc"] = locations["adjCoordinateUncertainty"].where(
        locations["adjCoordinateUncertainty"].notna(),
        locations["maxUncertainty"] + 3,
    )
    monumented = locations["adjCoordinateUncertainty"].notna()
    locations.loc[monumented, "tot_unc"] = (
        locations.loc[monumented, "adjCoordinateUncertainty"] + 1
    )

    latlong = calc_lat_long(
        locations.get("easting", []),
        locations.get("northing", []),
        locations.get("utmZone", []),
    )
    locations["adjDecimalLatitude"] = latlong["decimalLatitude"]
    locations["adjDecimalLongitude"] = latlong["decimalLongitude"]
    relevant = [
        "points",
        "utmZone",
        "northing",
        "easting",
        "tot_unc",
        "adjDecimalLatitude",
        "adjDecimalLongitude",
        "elevation",
        "namedLocationElevUncertainty",
        "locationCurrent",
        "locationStartDate",
        "locationEndDate",
    ]
    relevant = [column for column in relevant if column in locations]
    locations = locations.loc[:, relevant].rename(
        columns={
            "northing": "adjNorthing",
            "easting": "adjEasting",
            "tot_unc": "adjCoordinateUncertainty",
            "elevation": "adjElevation",
            "namedLocationElevUncertainty": "adjElevationUncertainty",
        }
    )
    output = data_mapped.merge(locations, how="left", on="points")
    if _location_history_present(output) and "collectDate" in output:
        output = find_date_match(output, loc_col="points", rec_date="collectDate")
    result = pd.concat([output, data_x], ignore_index=True, sort=False)
    return result.sort_values("_rowid").drop(columns=["_rowid"])


def get_loc_phe(data, token=None):
    """Calculate precise plant-phenology locations."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    frame["_rowid"] = range(len(frame))
    phenocam = frame.loc[
        frame.get("subtypeSpecification", pd.Series(dtype=str)).eq("phenocam")
    ].copy()
    regular = frame.loc[
        ~frame.get("subtypeSpecification", pd.Series(dtype=str)).eq("phenocam")
    ].copy()

    if not phenocam.empty:
        phenocam["geodeticDatum"] = phenocam.get("sampleGeodeticDatum")
        phenocam["adjDecimalLatitude"] = phenocam.get("sampleLatitude")
        phenocam["adjDecimalLongitude"] = phenocam.get("sampleLongitude")
        phenocam["adjCoordinateUncertainty"] = phenocam.get(
            "sampleCoordinateUncertainty"
        )
        phenocam["adjElevation"] = phenocam.get("sampleElevation")
        phenocam["adjElevationUncertainty"] = phenocam.get(
            "sampleElevationUncertainty"
        )
        zones = get_loc_by_name(
            phenocam,
            loc_col="namedLocation",
            loc_only=True,
            history=False,
            token=token,
        )
        zone_lookup = zones.loc[:, ["namedLocation", "utmZone"]].drop_duplicates()
        phenocam = phenocam.merge(
            zone_lookup, how="left", on="namedLocation"
        )
        eastnorth = calc_east_north(
            phenocam["adjDecimalLatitude"],
            phenocam["adjDecimalLongitude"],
            phenocam["utmZone"],
        )
        phenocam["adjEasting"] = eastnorth["easting"]
        phenocam["adjNorthing"] = eastnorth["northing"]

    nogeo = regular.loc[
        regular.get("transectMeter", pd.Series(dtype=float)).isna()
        | regular.get("directionFromTransect", pd.Series(dtype=object)).isna()
    ].copy()
    regular = regular.loc[
        ~(
            regular.get("transectMeter", pd.Series(dtype=float)).isna()
            | regular.get(
                "directionFromTransect", pd.Series(dtype=object)
            ).isna()
        )
    ].copy()

    corners = []
    for name in pd.unique(regular["namedLocation"].dropna()):
        for point in ("N", "E", "S", "W", "NE", "SE", "SW", "NW"):
            corners.append({"namedLocation": f"{name}.{point}"})
    corner_frame = pd.DataFrame(corners)
    if not corner_frame.empty:
        point_data = get_loc_by_name(
            corner_frame,
            loc_col="namedLocation",
            loc_only=True,
            history=True,
            token=token,
        )
    else:
        point_data = pd.DataFrame()

    def distance_from_last(distance):
        if pd.isna(distance):
            return pd.NA
        while distance > 100:
            distance -= 100
        return distance

    regular["distFromLastPoint"] = regular["transectMeter"].map(distance_from_last)
    regular["referencePoint_tempA"] = pd.NA
    regular["referencePoint_tempB"] = pd.NA
    meter = pd.to_numeric(regular["transectMeter"], errors="coerce")
    regular.loc[meter.between(0, 100), ["referencePoint_tempA", "referencePoint_tempB"]] = ["SW", "W"]
    regular.loc[meter.gt(100) & meter.le(200), ["referencePoint_tempA", "referencePoint_tempB"]] = ["W", "NW"]
    regular.loc[meter.gt(200) & meter.le(300), ["referencePoint_tempA", "referencePoint_tempB"]] = ["NW", "N"]
    regular.loc[meter.gt(300) & meter.le(400), ["referencePoint_tempA", "referencePoint_tempB"]] = ["N", "NE"]
    regular.loc[meter.gt(400) & meter.le(500), ["referencePoint_tempA", "referencePoint_tempB"]] = ["NE", "E"]
    regular.loc[meter.ge(500) & meter.le(600), ["referencePoint_tempA", "referencePoint_tempB"]] = ["E", "SE"]
    regular.loc[meter.gt(600) & meter.le(700), ["referencePoint_tempA", "referencePoint_tempB"]] = ["SE", "S"]
    regular.loc[meter.gt(700) & meter.le(800), ["referencePoint_tempA", "referencePoint_tempB"]] = ["S", "SW"]

    regular["offset_sign"] = pd.NA
    direction = regular.get("directionFromTransect", pd.Series(dtype=object))
    regular.loc[meter.le(200) & direction.eq("Left"), "offset_sign"] = "W"
    regular.loc[meter.gt(200) & meter.le(400) & direction.eq("Left"), "offset_sign"] = "N"
    regular.loc[meter.gt(400) & meter.le(600) & direction.eq("Left"), "offset_sign"] = "E"
    regular.loc[meter.gt(600) & meter.le(800) & direction.eq("Left"), "offset_sign"] = "S"
    regular.loc[meter.le(200) & direction.eq("Right"), "offset_sign"] = "E"
    regular.loc[meter.gt(200) & meter.le(400) & direction.eq("Right"), "offset_sign"] = "S"
    regular.loc[meter.gt(400) & meter.le(600) & direction.eq("Right"), "offset_sign"] = "W"
    regular.loc[meter.gt(600) & meter.le(800) & direction.eq("Right"), "offset_sign"] = "N"

    regular["adjEasting"] = pd.NA
    regular["adjNorthing"] = pd.NA
    regular["adjElevation"] = pd.NA
    regular["adjCoordinateUncertainty"] = pd.NA
    regular["utmZone"] = pd.NA
    for index, row in regular.iterrows():
        name = str(row["namedLocation"])
        data_points = point_data.loc[
            point_data["namedLocation"].astype(str).str.startswith(name)
        ].copy()
        if data_points.empty:
            continue
        if _location_history_present(data_points) and "date" in regular:
            record_date = row.get("date")
            data_points = data_points.copy()
            data_points["uid"] = str(index)
            data_points["date"] = record_date
            try:
                data_points = find_date_match(
                    data_points, loc_col="namedLocation", rec_date="date"
                )
            except Exception:
                pass
        point_a = data_points.loc[
            data_points["locationPointID"].astype(str).eq(
                str(row["referencePoint_tempA"])
            )
        ]
        point_b = data_points.loc[
            data_points["locationPointID"].astype(str).eq(
                str(row["referencePoint_tempB"])
            )
        ]
        if point_a.empty or point_b.empty:
            continue
        east_a = pd.to_numeric(point_a.iloc[0].get("easting"), errors="coerce")
        east_b = pd.to_numeric(point_b.iloc[0].get("easting"), errors="coerce")
        north_a = pd.to_numeric(point_a.iloc[0].get("northing"), errors="coerce")
        north_b = pd.to_numeric(point_b.iloc[0].get("northing"), errors="coerce")
        elev_a = pd.to_numeric(point_a.iloc[0].get("elevation"), errors="coerce")
        elev_b = pd.to_numeric(point_b.iloc[0].get("elevation"), errors="coerce")
        distance = pd.to_numeric(row["distFromLastPoint"], errors="coerce")
        if pd.isna(distance):
            continue
        weights = [100 - distance, distance]
        if pd.notna(east_a) and pd.notna(east_b) and pd.notna(north_a) and pd.notna(north_b):
            regular.at[index, "adjEasting"] = (
                east_a * weights[0] + east_b * weights[1]
            ) / 100
            regular.at[index, "adjNorthing"] = (
                north_a * weights[0] + north_b * weights[1]
            ) / 100
            uncertainty = [
                pd.to_numeric(point_a.iloc[0].get("namedLocationCoordUncertainty"), errors="coerce"),
                pd.to_numeric(point_b.iloc[0].get("namedLocationCoordUncertainty"), errors="coerce"),
            ]
            regular.at[index, "adjCoordinateUncertainty"] = (
                max([value for value in uncertainty if pd.notna(value)], default=pd.NA) + 2
            )
        if pd.notna(elev_a) and pd.notna(elev_b):
            regular.at[index, "adjElevation"] = (
                elev_a * weights[0] + elev_b * weights[1]
            ) / 100
        offset = pd.to_numeric(row["ninetyDegreeDistance"], errors="coerce")
        if pd.notna(offset):
            if row["offset_sign"] == "N":
                regular.at[index, "adjNorthing"] += offset
            elif row["offset_sign"] == "E":
                regular.at[index, "adjEasting"] += offset
            elif row["offset_sign"] == "W":
                regular.at[index, "adjEasting"] -= offset
            elif row["offset_sign"] == "S":
                regular.at[index, "adjNorthing"] -= offset
        regular.at[index, "utmZone"] = point_a.iloc[0].get("utmZone")

    if not regular.empty:
        latlong = calc_lat_long(
            regular["adjEasting"], regular["adjNorthing"], regular["utmZone"]
        )
        regular["adjDecimalLatitude"] = latlong["decimalLatitude"]
        regular["adjDecimalLongitude"] = latlong["decimalLongitude"]
        regular["adjElevationUncertainty"] = pd.NA

    result = pd.concat(
        [regular, nogeo, phenocam],
        ignore_index=True,
        sort=False,
    )
    return result.sort_values("_rowid").drop(
        columns=[
            "_rowid",
            "referencePoint_tempA",
            "referencePoint_tempB",
            "offset_sign",
            "distFromLastPoint",
        ],
        errors="ignore",
    )


def get_loc_sim(data, token=None):
    """Resolve named locations listed in site-management locationID fields."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    location_lists = []
    location_set = set()
    for value in frame.get("locationID", []):
        names = [item.strip() for item in str(value).split(",") if item.strip()]
        location_lists.append(names)
        location_set.update(names)
    if not location_set:
        return frame

    loc_frame = pd.DataFrame({"namedLocation": sorted(location_set)})
    loc_data = get_loc_by_name(
        loc_frame,
        loc_col="namedLocation",
        loc_only=True,
        history=True,
        token=token,
    )
    loc_lookup = loc_data.copy()
    if "decimalLatitude" in loc_lookup and "easting" in loc_lookup:
        missing_easting = loc_lookup["easting"].isna()
        if missing_easting.any():
            loc_is = loc_lookup.loc[missing_easting].copy()
            loc_lookup = loc_lookup.loc[~missing_easting].copy()
            has_latlong = loc_is["decimalLatitude"].notna() & loc_is["decimalLongitude"].notna()
            latlong_rows = loc_is.loc[has_latlong].copy()
            no_latlong_rows = loc_is.loc[~has_latlong].copy()
            if not latlong_rows.empty:
                if "utmZone" not in latlong_rows:
                    latlong_rows["utmZone"] = pd.NA
                eastnorth = calc_east_north(
                    latlong_rows["decimalLatitude"],
                    latlong_rows["decimalLongitude"],
                    latlong_rows["utmZone"],
                )
                latlong_rows["easting"] = eastnorth["easting"]
                latlong_rows["northing"] = eastnorth["northing"]
            loc_is = pd.concat([no_latlong_rows, latlong_rows], ignore_index=True)

            if "xOffset" in loc_is:
                reference_mask = (
                    loc_is["xOffset"].notna()
                    & loc_is.get("referenceLocation.locationUtmEasting").notna()
                ) if "referenceLocation.locationUtmEasting" in loc_is else pd.Series(False, index=loc_is.index)
                if reference_mask.any():
                    loc_is.loc[reference_mask, "easting"] = (
                        pd.to_numeric(loc_is.loc[reference_mask, "referenceLocation.locationUtmEasting"], errors="coerce")
                        + pd.to_numeric(loc_is.loc[reference_mask, "xOffset"], errors="coerce")
                    )
                    loc_is.loc[reference_mask, "northing"] = (
                        pd.to_numeric(loc_is.loc[reference_mask, "referenceLocation.locationUtmNorthing"], errors="coerce")
                        + pd.to_numeric(loc_is.loc[reference_mask, "yOffset"], errors="coerce")
                    )
                    loc_is.loc[reference_mask, "elevation"] = (
                        pd.to_numeric(loc_is.loc[reference_mask, "referenceLocation.locationElevation"], errors="coerce")
                        + pd.to_numeric(loc_is.loc[reference_mask, "zOffset"], errors="coerce")
                    )
                    latlong = calc_lat_long(
                        loc_is.loc[reference_mask, "easting"],
                        loc_is.loc[reference_mask, "northing"],
                        loc_is.loc[reference_mask, "utmZone"],
                    )
                    loc_is.loc[reference_mask, "decimalLatitude"] = latlong["decimalLatitude"]
                    loc_is.loc[reference_mask, "decimalLongitude"] = latlong["decimalLongitude"]
            loc_lookup = pd.concat([loc_lookup, loc_is], ignore_index=True)

    expanded = []
    for index, names in enumerate(location_lists):
        loc_sub = loc_lookup.loc[
            loc_lookup["namedLocation"].isin(names)
        ].copy()
        if "startDate" in frame and "endDate" in frame:
            start_date = pd.Timestamp(frame.iloc[index].get("startDate"))
            end_date = pd.Timestamp(frame.iloc[index].get("endDate"))
            if "locationEndDate" in loc_sub:
                loc_sub = loc_sub[
                    loc_sub["locationEndDate"].isna()
                    | (
                        pd.to_datetime(loc_sub["locationEndDate"], errors="coerce")
                        >= end_date
                    )
                ]
        expanded.append(loc_sub)
    frame["locationID"] = expanded
    return frame


def get_loc_spc(data, token=None):
    """Calculate precise soil-characterization sample locations."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    frame["_rowid"] = range(len(frame))
    locations = get_loc_by_name(
        frame, loc_col="namedLocation", loc_only=True, history=True, token=token
    )
    output = frame.merge(
        _location_columns_for_merge(locations),
        how="left",
        on="namedLocation",
    )
    if _location_history_present(output) and "collectDate" in output:
        output = find_date_match(output, loc_col="namedLocation", rec_date="collectDate")

    east = pd.to_numeric(output["adjEasting"], errors="coerce").copy()
    north = pd.to_numeric(output["adjNorthing"], errors="coerce").copy()
    corner = output.get("referenceCorner", pd.Series("", index=output.index))
    offsets = {
        "SW20": (-10, -10),
        "SW40": (-20, -20),
        "SE20": (10, -10),
        "SE40": (20, -20),
        "NE20": (10, 10),
        "NE40": (20, 20),
        "NW20": (-10, 10),
        "NW40": (-20, 20),
    }
    ref_east = east.copy()
    ref_north = north.copy()
    for corner_name, (east_offset, north_offset) in offsets.items():
        mask = corner.eq(corner_name)
        ref_east.loc[mask] = east.loc[mask] + east_offset
        ref_north.loc[mask] = north.loc[mask] + north_offset
    distance = pd.to_numeric(output.get("sampleDistance"), errors="coerce")
    bearing = pd.to_numeric(output.get("sampleBearing"), errors="coerce") * 3.141592653589793 / 180
    output["adjEasting"] = ref_east + distance * [math.sin(value) for value in bearing]
    output["adjNorthing"] = ref_north + distance * [math.cos(value) for value in bearing]
    latlong = calc_lat_long(
        output["adjEasting"],
        output["adjNorthing"],
        output.get("utmZone", []),
    )
    output["adjDecimalLatitude"] = latlong["decimalLatitude"]
    output["adjDecimalLongitude"] = latlong["decimalLongitude"]
    for column in ("adjCoordinateUncertainty", "adjElevationUncertainty"):
        if column in output:
            output[column] = pd.to_numeric(output[column], errors="coerce") + 1
    return output.sort_values("_rowid").drop(columns=["_rowid"])


def get_loc_vst_mapped(data, token=None):
    """Calculate locations for mapped woody vegetation individuals."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    frame["_rowid"] = range(len(frame))
    unmapped = frame.loc[frame["pointID"].isna()].copy()
    mapped = frame.loc[frame["pointID"].notna()].copy()
    if mapped.empty:
        raise ValueError("There are no mapped individuals in the input data table.")
    mapped = mapped.copy()
    mapped["points"] = (
        mapped["namedLocation"].astype(str)
        + "."
        + mapped["pointID"].astype(str)
    )
    locations = get_loc_by_name(
        mapped, loc_col="points", loc_only=True, history=True, token=token
    )
    point_locations = _location_columns_for_merge(locations).rename(
        columns={"namedLocation": "points"}
    )
    output = mapped.merge(point_locations, how="left", on="points")
    if _location_history_present(output) and "date" in output:
        output = find_date_match(output, loc_col="points", rec_date="date")
    distance = pd.to_numeric(output["stemDistance"], errors="coerce")
    azimuth = pd.to_numeric(output["stemAzimuth"], errors="coerce") * 3.141592653589793 / 180
    output["adjEasting"] = pd.to_numeric(output["adjEasting"], errors="coerce") + distance * [math.sin(value) for value in azimuth]
    output["adjNorthing"] = pd.to_numeric(output["adjNorthing"], errors="coerce") + distance * [math.cos(value) for value in azimuth]
    latlong = calc_lat_long(
        output["adjEasting"], output["adjNorthing"], output["utmZone"]
    )
    output["adjDecimalLatitude"] = latlong["decimalLatitude"]
    output["adjDecimalLongitude"] = latlong["decimalLongitude"]
    if "adjCoordinateUncertainty" in output:
        output["adjCoordinateUncertainty"] = pd.to_numeric(output["adjCoordinateUncertainty"], errors="coerce") + 0.6
    if "adjElevationUncertainty" in output:
        output["adjElevationUncertainty"] = pd.to_numeric(output["adjElevationUncertainty"], errors="coerce") + 1
    result = pd.concat([output, unmapped], ignore_index=True, sort=False)
    return result.sort_values("_rowid").drop(columns=["_rowid", "points"], errors="ignore")


def get_loc_vst_subplots(data, token=None):
    """Calculate locations for vegetation-structure subplots."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    frame["_rowid"] = range(len(frame))
    frame["subplots"] = (
        frame["namedLocation"].astype(str)
        + "."
        + frame["subplotID"].astype(str)
    )
    locations = get_loc_by_name(
        frame, loc_col="subplots", loc_only=True, history=True, token=token
    )
    locations = locations.rename(columns={"namedLocation": "subplots"}).copy()
    subplot_size = pd.to_numeric(
        locations.get("subplotSize", locations.get("Value.for.Subplot.size", pd.Series(dtype=float))),
        errors="coerce",
    )
    locations["namedLocationCoordUncertainty"] = (
        pd.to_numeric(
            locations.get("namedLocationCoordUncertainty"), errors="coerce"
        )
        + subplot_size / 2
    )
    output_locations = locations.loc[
        :,
        [
            "subplots",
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
        ],
    ].rename(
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
    output = frame.merge(output_locations, how="left", on="subplots")
    if _location_history_present(output) and "date" in output:
        output = find_date_match(output, loc_col="subplots", rec_date="date")
    return output.sort_values("_rowid").drop(columns=["_rowid"])


def get_loc_cdw_density(data, token=None):
    """Calculate coarse-downed-wood density locations."""
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    frame["_rowid"] = range(len(frame))
    unmapped = frame.loc[
        frame["logDistance"].isna() | frame["logAzimuth"].isna()
    ].copy()
    mapped = frame.loc[
        frame["logDistance"].notna() & frame["logAzimuth"].notna()
    ].copy()
    point_output = None
    if not mapped.empty:
        mapped = mapped.copy()
        mapped["points"] = (
            mapped["namedLocation"].astype(str)
            + "."
            + mapped["pointID"].astype(str).str[:2]
        )
        locations = get_loc_by_name(
            mapped, loc_col="points", loc_only=True, history=True, token=token
        )
        point_output = mapped.merge(
            _location_columns_for_merge(locations).rename(
                columns={"namedLocation": "points"}
            ),
            how="left",
            on="points",
        )
        if _location_history_present(point_output) and "date" in point_output:
            point_output = find_date_match(
                point_output, loc_col="points", rec_date="date"
            )
        corrected = pd.to_numeric(point_output["logAzimuth"], errors="coerce") + 180
        distance = pd.to_numeric(point_output["logDistance"], errors="coerce")
        azimuth = corrected * 3.141592653589793 / 180
        point_output["adjEasting"] = pd.to_numeric(point_output["adjEasting"], errors="coerce") + distance * [math.sin(value) for value in azimuth]
        point_output["adjNorthing"] = pd.to_numeric(point_output["adjNorthing"], errors="coerce") + distance * [math.cos(value) for value in azimuth]
        latlong = calc_lat_long(
            point_output["adjEasting"],
            point_output["adjNorthing"],
            point_output["utmZone"],
        )
        point_output["adjDecimalLatitude"] = latlong["decimalLatitude"]
        point_output["adjDecimalLongitude"] = latlong["decimalLongitude"]
        for column in ("adjCoordinateUncertainty", "adjElevationUncertainty"):
            if column in point_output:
                point_output[column] = pd.to_numeric(point_output[column], errors="coerce") + 0.6

    gps_output = None
    gps = unmapped.loc[
        unmapped["sampleEasting"].notna() & unmapped["sampleNorthing"].notna()
    ].copy()
    if not gps.empty:
        gps["adjEasting"] = gps["sampleEasting"]
        gps["adjNorthing"] = gps["sampleNorthing"]
        gps["adjCoordinateUncertainty"] = gps.get("coordinateUncertainty")
        gps["adjElevation"] = gps.get("elevation")
        gps["adjElevationUncertainty"] = gps.get("elevationUncertainty")
        gps_zones = get_loc_by_name(
            gps,
            loc_col="namedLocation",
            loc_only=True,
            history=False,
            token=token,
        )
        gps_output = gps.merge(
            gps_zones.loc[:, ["namedLocation", "utmZone"]],
            how="left",
            on="namedLocation",
        )
        latlong = calc_lat_long(
            gps_output["adjEasting"],
            gps_output["adjNorthing"],
            gps_output["utmZone"],
        )
        gps_output["adjDecimalLatitude"] = latlong["decimalLatitude"]
        gps_output["adjDecimalLongitude"] = latlong["decimalLongitude"]

    unlocated = unmapped.loc[
        unmapped["sampleEasting"].isna() | unmapped["sampleNorthing"].isna()
    ].copy()
    result = pd.concat(
        [frame for frame in (point_output, gps_output, unlocated) if frame is not None],
        ignore_index=True,
        sort=False,
    )
    return result.sort_values("_rowid").drop(columns=["_rowid"])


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
    elif data_prod == "bet_fielddata":
        output = get_loc_bet(frame, token=token)
    elif data_prod in ("brd_perpoint", "brd_countdata"):
        output = get_loc_brd(frame, data_prod=data_prod, token=token)
    elif data_prod == "cdw_fieldtally":
        output = get_loc_cdw(frame, token=token)
    elif data_prod == "cdw_densitylog":
        output = get_loc_cdw_density(frame, token=token)
    elif data_prod == "dhp_perimagefile":
        output = get_loc_dhp(frame, token=token)
    elif data_prod in ("div_1m2Data", "div_10m2Data100m2Data"):
        output = get_loc_div(frame, token=token)
    elif data_prod == "mam_pertrapnight":
        output = get_loc_mam(frame, token=token)
    elif data_prod == "phe_perindividual":
        output = get_loc_phe(frame, token=token)
    elif data_prod == "sim_eventData":
        output = get_loc_sim(frame, token=token)
    elif data_prod == "spc_perplot":
        output = get_loc_spc(frame, token=token)
    elif data_prod == "vst_mappingandtagging":
        logging.info(
            "Locations will be calculated only for mapped woody individuals."
        )
        output = get_loc_vst_mapped(frame, token=token)
    elif data_prod in (
        "vst_apparentindividual",
        "vst_non-woody",
        "vst_shrubgroup",
    ):
        logging.info(
            "Locations will be calculated for all subplots."
        )
        output = get_loc_vst_subplots(frame, token=token)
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
getLocBET = get_loc_bet
getLocBRD = get_loc_brd
getLocCDW = get_loc_cdw
getLocCDWdensity = get_loc_cdw_density
getLocDHP = get_loc_dhp
getLocDIV = get_loc_div
getLocMAM = get_loc_mam
getLocPHE = get_loc_phe
getLocSIM = get_loc_sim
getLocSPC = get_loc_spc
getLocVSTmapped = get_loc_vst_mapped
getLocVSTsubplots = get_loc_vst_subplots

