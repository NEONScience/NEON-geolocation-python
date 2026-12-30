#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import requests
import os
import time
import base64
import ast
import platform
import importlib.metadata
import logging

logging.basicConfig(level=logging.INFO, format="%(message)s")

# Set global user agent
vers = importlib.metadata.version("neonutilities")
plat = platform.python_version()
osplat = platform.platform()

usera = f"neonutilities/{vers} Python/{plat} {osplat}"

# Set the base URL for the NEON API
baseurl = os.environ.get("NEON_API_URL")
if baseurl is None:
    baseurl = "https://data.neonscience.org/api/v0/"

def print_base_url():
    """
    Prints the base URL for the NEON API. This is useful for debugging and ensuring the correct API endpoint is being accessed.

    Parameters
    --------
    None

    Return
    --------
    The currently set base URL for the NEON API.

    Created on June 22 2026

    @author: Claire Lunch
    """
    print(baseurl)


def token_date(token, rval="string"):
    """

    Find the expiration date of a user-specific API token generated within data.neonscience.org user accounts.

    Parameters
    --------
    token: User specific API token (generated within data.neonscience.org user accounts).
    rval: Should returned value be a string or a time value? Defaults to string.

    Return
    --------
    Date of expiration in local time
    
    Created on Jan 13 2026

    @author: Claire Lunch
    """
    
    splittoken = token.split(".")
    # + "===" added here as "padding" required to make all tokens interpretable
    dubsplit = base64.urlsafe_b64decode(splittoken[1] + "===")
    dictsplit = ast.literal_eval(dubsplit.decode("utf-8"))
    if "exp" in dictsplit.keys():
        expsplit = dictsplit["exp"]
        if rval=="string":
            expdate = time.asctime(time.localtime(expsplit))
            return(expdate)
        else:
            return(expsplit)
    else:
        logging.info("No expiration date found for API token.")
        return None


def token_check(token):
    """

    Check whether a NEON API token has expired.

    Parameters
    --------
    token: User specific API token (generated within data.neonscience.org user accounts).

    Return
    --------
    The original token, if unexpired. If expired, return None.
    
    Created on Jan 13 2026

    @author: Claire Lunch
    """
    
    try:
        expdate = token_date(token, rval="time")
    except Exception:
        logging.info("API token expiration date could not be determined.")
        return(token)
    
    if(expdate is None):
        return(token)
    else:
        if time.time() > expdate:
            logging.info("API token has expired. Go to your NEON user account to generate a new token.")
            token = None
        return(token)
    

def auth_check(token):
    """

    Check whether the user can connect to NEON data files.

    Parameters
    --------
    token: User specific API token (generated within data.neonscience.org user accounts).

    Return
    --------
    Silent if authentication succeeds. If authentication fails and no token was provided, prompts the user to generate a token.
    
    Created on May 18 2026

    @author: Claire Lunch
    """
    
    # check for access to the data query endpoint to test whether token is valid
    # this query should have data, but would be ok if it didn't - still get status code 200 if auth is good
    authcheck = requests.get(
        url=baseurl + "data/query?productCode=DP1.10003.001&siteCode=BART&startDateMonth=2023-01&endDateMonth=2023-12&release=RELEASE-2025", 
        headers={
            "X-API-TOKEN": token,
            "accept": "application/json",
            "User-Agent": usera,
            })
    if authcheck.status_code != 200:
        if token is None:
            raise ConnectionError(
                "API token was not provided, was invalid, or has expired. As of June 2026, NEON requires an API token for data download. To get a token, go to your user account at neonscience.org"
            )
        else:
            logging.info(
                "There was a problem connecting to the NEON API. Code will attempt to proceed but data access may fail."
            )
    return None


def get_api(api_url, token=None):
    """

    Accesses the API with options to use the user-specific API token generated within data.neonscience.org user accounts.

    Parameters
    --------
    api_url: The API endpoint URL.
    token: User specific API token (generated within data.neonscience.org user accounts). Optional.

    Return
    --------
    API GET response containing status code and data that can be parsed into a json file

    Example
    --------
    Get the sample class for a surface water particulate stable isotope sample

    >>> sample_get = get_api(api_url='https://data.neonscience.org/api/v0/samples/classes?sampleTag=MCRA.SS.20230425.POM.1',token=None)

    Created on Fri Aug 30 2023

    @author: Zachary Nickerson
    """

    def get_status_code_meaning(status_code):
        return requests.status_codes._codes[status_code][0]

    # Check internet connection
    try:
        check_connection = requests.get(
            baseurl + "products/DP1.00001.001", headers={"User-Agent": usera}
        )
        if check_connection.status_code != 200:
            status_code = check_connection.status_code
            status_code_meaning = get_status_code_meaning(status_code)
            raise ConnectionError(
                f"Request failed with status code {status_code}, indicating '{status_code_meaning}'\n"
            )
    except Exception:  # ConnectionError as e
        raise ConnectionError("Connection error. Cannot access NEON API.\n")

    # Make 5 request attempts. If the rate limit is reached, pause for the
    # burst reset time to try again.
    j = 1

    while j <= 5:
        # Try making the request
        try:
            # Construct URL either with or without token
            if token is None:
                response = requests.get(
                    api_url, headers={"accept": "application/json", "User-Agent": usera}
                )
            else:
                response = requests.get(
                    api_url,
                    headers={
                        "X-API-TOKEN": token,
                        "accept": "application/json",
                        "User-Agent": usera,
                    },
                )

            # Check for successful response
            if response.status_code == 200:
                if "x-ratelimit-limit" in response.headers:
                    # Retry get request if rate limit is reached
                    limit_remain = response.headers.get("x-ratelimit-remaining")

                    if int(limit_remain) < 1:
                        # Wait for the reset time
                        time_reset = response.headers.get("x-ratelimit-reset")
                        logging.info(
                            f"Rate limit reached. Pausing for {time_reset} seconds to reset.\n"
                        )
                        time.sleep(int(time_reset))
                        # Increment loop to retry request attempt
                        j += 1

                    else:
                        # If rate limit is not reached, exit out of loop
                        j += 5

                else:
                    # If x-ratelimit-limit not found in headers, exit out of
                    # loop (don't need to retry because of rate-limit)
                    j += 5

            else:
                # Return nothing if request failed (status code is not 200)
                # Print the status code and it's meaning
                status_code_meaning = get_status_code_meaning(response.status_code)
                raise ConnectionError(
                    f"Request failed with status code {response.status_code}, indicating '{status_code_meaning}'\n"
                )

            return response

        except Exception as error:
            print(error)
            return None


def get_api_headers(api_url, token=None):
    """

    Accesses the API with options to use the user-specific API token generated within neon.datascience user accounts.

    Parameters
    --------
    api_url: The API endpoint URL.
    token: User specific API token (generated within neon.datascience user accounts). Optional.

    Return
    --------
    The header only from an API GET response

    Created on Feb 26 2024

    Adapted from get_api
    @author: Zachary Nickerson
    @author: Claire Lunch
    """

    def get_status_code_meaning(status_code):
        return requests.status_codes._codes[status_code][0]

    # Check internet connection
    try:
        check_connection = requests.head(
            baseurl + "products/DP1.00001.001", headers={"User-Agent": usera}
        )
        if check_connection.status_code != 200:
            status_code = check_connection.status_code
            status_code_meaning = get_status_code_meaning(status_code)
            raise ConnectionError(
                f"Request failed with status code {status_code}, indicating '{status_code_meaning}'\n"
            )
    except Exception:  # ConnectionError as e
        raise ConnectionError(
            "Connection error. Cannot access NEON API.\n"
        )

    # Make 5 request attempts. If the rate limit is reached, pause for the
    # burst reset time to try again.
    j = 1

    while j <= 5:
        # Try making the request
        try:
            # Construct URL either with or without token
            if token is None:
                response = requests.head(
                    api_url, headers={"accept": "application/json", "User-Agent": usera}
                )
            else:
                response = requests.head(
                    api_url,
                    headers={
                        "X-API-TOKEN": token,
                        "accept": "application/json",
                        "User-Agent": usera,
                    },
                )

            # Check for successful response
            if response.status_code == 200:
                if "x-ratelimit-limit" in response.headers:
                    # Retry get request if rate limit is reached
                    limit_remain = response.headers.get("x-ratelimit-remaining")

                    if int(limit_remain) < 1:
                        # Wait for the reset time
                        time_reset = response.headers.get("x-ratelimit-reset")
                        logging.info(
                            f"Rate limit reached. Pausing for {time_reset} seconds to reset.\n"
                        )
                        time.sleep(int(time_reset))
                        # Increment loop to retry request attempt
                        j += 1

                    else:
                        # If rate limit is not reached, exit out of loop
                        j += 5

                else:
                    # If x-ratelimit-limit not found in headers, exit out of
                    # loop (don't need to retry because of rate-limit)
                    j += 5

            else:
                # Return nothing if request failed (status code is not 200)
                # Print the status code and it's meaning
                status_code_meaning = get_status_code_meaning(response.status_code)
                raise ConnectionError(
                    f"Request failed with status code {response.status_code}, indicating '{status_code_meaning}'\n"
                )

            return response

        except Exception:
            raise ConnectionError(
                "No response. NEON API may be unavailable, check NEON data portal for outage alerts. If the problem persists and can't be traced to an outage alert, check your computer for firewall or other security settings preventing Python from accessing the internet."
            )
