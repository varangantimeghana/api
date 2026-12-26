
import os
import queue
import threading
import argparse
import requests
import tkinter as tk
from tkinter import messagebox
from dotenv import load_dotenv
from datetime import datetime, timezone

# Load API key from .env file
load_dotenv()
API_KEY = os.getenv("OPENWEATHER_API_KEY")

BASE_URL = "https://api.openweathermap.org/data/2.5"
CITY_PLACEHOLDER = "Enter city name"

# Temporary cache: city results are reused for 10 minutes
weather_cache = {}
CACHE_DURATION = 600
weather_results = queue.Queue()


def weather_description(weather_code):
    """Convert an Open-Meteo weather code into readable text."""
    codes = {
        0: "Clear Sky",
        1: "Mainly Clear",
        2: "Partly Cloudy",
        3: "Overcast",
        45: "Fog",
        48: "Depositing Rime Fog",
        51: "Light Drizzle",
        53: "Moderate Drizzle",
        55: "Dense Drizzle",
        56: "Light Freezing Drizzle",
        57: "Dense Freezing Drizzle",
        61: "Light Rain",
        63: "Moderate Rain",
        65: "Heavy Rain",
        66: "Light Freezing Rain",
        67: "Heavy Freezing Rain",
        71: "Light Snow",
        73: "Moderate Snow",
        75: "Heavy Snow",
        77: "Snow Grains",
        80: "Light Rain Showers",
        81: "Moderate Rain Showers",
        82: "Heavy Rain Showers",
        85: "Light Snow Showers",
        86: "Heavy Snow Showers",
        95: "Thunderstorm",
        96: "Thunderstorm with Light Hail",
        99: "Thunderstorm with Heavy Hail",
    }
    return codes.get(weather_code, "Unknown")


def get_open_meteo_weather(city):
    """Fetch live weather from Open-Meteo when no API key is configured."""
    geocode_response = requests.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": city, "count": 1, "language": "en", "format": "json"},
        timeout=10,
    )
    geocode_response.raise_for_status()
    geocode_data = geocode_response.json()

    locations = geocode_data.get("results") or []
    if not locations:
        raise ValueError("City not found. Please enter a valid city.")

    location = locations[0]
    weather_response = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": location["latitude"],
            "longitude": location["longitude"],
            "current": (
                "temperature_2m,relative_humidity_2m,apparent_temperature,"
                "surface_pressure,weather_code,wind_speed_10m"
            ),
            "daily": "temperature_2m_max,weather_code",
            "timezone": "auto",
            "forecast_days": 4,
        },
        timeout=10,
    )
    weather_response.raise_for_status()
    weather_data = weather_response.json()

    current = weather_data["current"]
    daily = weather_data["daily"]
    forecast = []
    for date, temperature, code in zip(
        daily["time"][1:4],
        daily["temperature_2m_max"][1:4],
        daily["weather_code"][1:4],
    ):
        forecast.append((
            date,
            {
                "temperature": temperature,
                "description": weather_description(code),
                "humidity": current["relative_humidity_2m"],
            },
        ))

    return {
        "city": location["name"],
        "country": location.get("country_code", ""),
        "temperature": current["temperature_2m"],
        "feels_like": current["apparent_temperature"],
        "humidity": current["relative_humidity_2m"],
        "pressure": round(current["surface_pressure"]),
        "description": weather_description(current["weather_code"]),
        "wind_speed": current["wind_speed_10m"],
        "forecast": forecast,
    }


def get_weather(city, api_key=None):
    """Fetch current weather and forecast for a city."""

    city = (city or "").strip()
    if not city or city == CITY_PLACEHOLDER:
        raise ValueError("Please enter a city name.")

    api_key = (api_key or API_KEY or "").strip()
    if not api_key:
        return get_open_meteo_weather(city)

    cache_key = (city.lower(), api_key)
    now = datetime.now(timezone.utc).timestamp()

    # Check cache
    if cache_key in weather_cache:
        saved_time, saved_data = weather_cache[cache_key]
        if now - saved_time < CACHE_DURATION:
            return saved_data
        del weather_cache[cache_key]

    # Current weather API
    current_url = f"{BASE_URL}/weather"

    params = {
        "q": city,
        "appid": api_key,
        "units": "metric"
    }

    try:
        response = requests.get(
            current_url, params=params, timeout=10
        )
    except requests.exceptions.RequestException:
        raise

    _raise_api_error(response)
    try:
        current_data = response.json()
    except requests.exceptions.JSONDecodeError as error:
        raise ValueError("The weather service returned invalid data.") from error

    try:
        temperature = current_data["main"]["temp"]
        feels_like = current_data["main"]["feels_like"]
        humidity = current_data["main"]["humidity"]
        pressure = current_data["main"]["pressure"]
        description = current_data["weather"][0]["description"].title()
        wind_speed = current_data["wind"]["speed"]
        city_name = current_data["name"]
        country = current_data["sys"]["country"]
    except (KeyError, IndexError, TypeError) as error:
        raise ValueError("Unexpected weather data received from the API.") from error

    # Forecast API
    forecast_url = f"{BASE_URL}/forecast"

    forecast_response = requests.get(
        forecast_url, params=params, timeout=10
    )

    _raise_api_error(forecast_response)
    try:
        forecast_data = forecast_response.json()
    except requests.exceptions.JSONDecodeError as error:
        raise ValueError("The weather service returned invalid forecast data.") from error

    # Get one forecast entry for each of the next 3 days
    daily_forecast = {}

    today = datetime.now(timezone.utc).date()
    try:
        forecast_items = forecast_data["list"]
    except (KeyError, TypeError) as error:
        raise ValueError("Unexpected forecast data received from the API.") from error

    for item in forecast_items:
        try:
            date = item["dt_txt"].split(" ")[0]
            forecast_date = datetime.strptime(date, "%Y-%m-%d").date()
            if forecast_date > today and date not in daily_forecast:
                daily_forecast[date] = {
                    "temperature": item["main"]["temp"],
                    "description": item["weather"][0]["description"].title(),
                    "humidity": item["main"]["humidity"]
                }
        except (KeyError, IndexError, TypeError, ValueError):
            continue

    result = {
        "city": city_name,
        "country": country,
        "temperature": temperature,
        "feels_like": feels_like,
        "humidity": humidity,
        "pressure": pressure,
        "description": description,
        "wind_speed": wind_speed,
        "forecast": list(daily_forecast.items())[:3]
    }

    # Save result in cache
    weather_cache[cache_key] = (now, result)

    return result


def _raise_api_error(response):
    """Raise a readable error for common OpenWeather API responses."""
    if response.status_code == 404:
        raise ValueError("City not found. Please enter a valid city.")
    if response.status_code == 401:
        raise ValueError(
            "Invalid API key or key not activated. Please check your key."
        )
    if response.status_code == 429:
        raise ValueError("Weather API rate limit reached. Please try again later.")
    response.raise_for_status()


def search_weather():
    """Display weather details in the application."""

    city = city_entry.get().strip()

    if not city or city == CITY_PLACEHOLDER:
        messagebox.showwarning(
            "Input Required", "Please enter a city name."
        )
        return

    search_button.config(state="disabled", text="Loading...")
    result_label.config(text="Fetching weather information...")
    api_key = api_key_entry.get()
    threading.Thread(
        target=fetch_weather,
        args=(city, api_key),
        daemon=True
    ).start()


def fetch_weather(city, api_key):
    """Fetch weather without blocking the Tkinter window."""
    try:
        data = get_weather(city, api_key)
        weather_results.put(("success", data))
    except ValueError as error:
        weather_results.put(("error", "Weather Error", str(error)))
    except requests.exceptions.Timeout:
        weather_results.put((
            "error",
            "Connection Error",
            "The weather service took too long to respond."
        ))
    except requests.exceptions.ConnectionError:
        weather_results.put((
            "error",
            "Connection Error",
            "Please check your internet connection."
        ))
    except requests.exceptions.HTTPError as error:
        status = error.response.status_code if error.response else "unknown"
        weather_results.put((
            "error",
            "API Error",
            f"Weather API request failed (HTTP {status})."
        ))
    except (KeyError, IndexError, TypeError):
        weather_results.put((
            "error",
            "Data Error",
            "Unexpected weather data received from the API."
        ))
    except requests.exceptions.RequestException as error:
        weather_results.put(("error", "Request Error", str(error)))


def process_weather_result():
    """Handle completed requests on Tkinter's main thread."""
    try:
        result = weather_results.get_nowait()
    except queue.Empty:
        root.after(100, process_weather_result)
        return

    if result[0] == "success":
        display_weather(result[1])
    else:
        display_error(result[1], result[2])
    root.after(100, process_weather_result)


def display_weather(data):
    """Show the returned weather data in the application."""
    try:
        output = (
            f"{data['city']}, {data['country']}\n"
            f"\nTemperature: {data['temperature']} deg C"
            f"\nFeels like: {data['feels_like']} deg C"
            f"\nWeather: {data['description']}"
            f"\nHumidity: {data['humidity']}%"
            f"\nWind speed: {data['wind_speed']} m/s"
            f"\nPressure: {data['pressure']} hPa"
            f"\n\n{'-' * 35}\n"
            f"       3-DAY FORECAST\n"
            f"{'-' * 35}\n"
        )

        if not data["forecast"]:
            output += "\nNo forecast information is available."

        for date, details in data["forecast"]:
            formatted_date = datetime.strptime(
                date, "%Y-%m-%d"
            ).strftime("%d %b %Y")

            output += (
                f"\n{formatted_date}"
                f"\n   Temperature: {details['temperature']} deg C"
                f"\n   Weather: {details['description']}"
                f"\n   Humidity: {details['humidity']}%\n"
            )

        result_label.config(text=output)
    except (KeyError, IndexError, TypeError, ValueError):
        display_error(
            "Data Error",
            "Unexpected weather data received from the API."
        )
    finally:
        search_button.config(state="normal", text="Get Weather")


def display_error(title, message):
    result_label.config(text="")
    search_button.config(state="normal", text="Get Weather")
    messagebox.showerror(title, message)


def print_weather(city, api_key):
    """Print weather output for command-line use."""
    try:
        data = get_weather(city, api_key)
    except ValueError as error:
        print(f"Weather Error: {error}")
        return 1
    except requests.exceptions.RequestException as error:
        print(f"Connection Error: {error}")
        return 1

    print(f"{data['city']}, {data['country']}")
    print(f"Temperature: {data['temperature']} deg C")
    print(f"Feels like: {data['feels_like']} deg C")
    print(f"Weather: {data['description']}")
    print(f"Humidity: {data['humidity']}%")
    print(f"Wind speed: {data['wind_speed']} m/s")
    print(f"Pressure: {data['pressure']} hPa")
    print("\n3-DAY FORECAST")
    if not data["forecast"]:
        print("No forecast information is available.")
    for date, details in data["forecast"]:
        formatted_date = datetime.strptime(date, "%Y-%m-%d").strftime("%d %b %Y")
        print(
            f"{formatted_date}: {details['temperature']} deg C, "
            f"{details['description']}, Humidity {details['humidity']}%"
        )
    return 0


# ---------------- GUI DESIGN ----------------


def main():
    parser = argparse.ArgumentParser(description="Live weather application")
    parser.add_argument(
        "--city",
        default=os.getenv("OPENWEATHER_CITY", "London"),
        help="City to display (default: OPENWEATHER_CITY or London)",
    )
    parser.add_argument(
        "--key",
        default=API_KEY,
        help="OpenWeather API key (default: OPENWEATHER_API_KEY)",
    )
    parser.add_argument(
        "--cli",
        action="store_true",
        help="Print weather to the terminal instead of opening the GUI",
    )
    args = parser.parse_args()

    if args.cli:
        raise SystemExit(print_weather(args.city, args.key))

    global root, api_key_entry, city_entry, search_button
    global result_label

    root = tk.Tk()
    root.title("Live Weather Application")
    root.geometry("550x750")
    root.configure(bg="#102A43")
    root.resizable(False, False)

    heading = tk.Label(
        root,
        text="LIVE WEATHER APP",
        font=("Arial", 23, "bold"),
        fg="white",
        bg="#102A43"
    )
    heading.pack(pady=25)

    subtitle = tk.Label(
        root,
        text="Check real-time weather anywhere in the world",
        font=("Arial", 11),
        fg="#BCCCDC",
        bg="#102A43"
    )
    subtitle.pack(pady=5)

    api_key_entry = tk.Entry(
        root,
        font=("Arial", 11),
        width=36,
        justify="center",
        relief="flat",
        bg="white",
        fg="#102A43",
        show="*"
    )
    api_key_entry.pack(pady=(12, 0), ipady=7)
    if args.key:
        api_key_entry.insert(0, args.key)

    api_key_hint = tk.Label(
        root,
        text="OpenWeather API key (optional; live fallback is available)",
        font=("Arial", 9),
        fg="#BCCCDC",
        bg="#102A43"
    )
    api_key_hint.pack(pady=(3, 0))

    city_entry = tk.Entry(
        root,
        font=("Arial", 15),
        width=28,
        justify="center",
        relief="flat",
        bg="white",
        fg="#102A43"
    )
    city_entry.pack(pady=20, ipady=10)
    city_entry.insert(0, args.city)

    def clear_placeholder(_event):
        if city_entry.get() == CITY_PLACEHOLDER:
            city_entry.delete(0, tk.END)

    def restore_placeholder(_event):
        if not city_entry.get():
            city_entry.insert(0, CITY_PLACEHOLDER)

    city_entry.bind("<FocusIn>", clear_placeholder)
    city_entry.bind("<FocusOut>", restore_placeholder)
    city_entry.bind("<Return>", lambda _event: search_weather())

    search_button = tk.Button(
        root,
        text="Get Weather",
        font=("Arial", 13, "bold"),
        bg="#00B4D8",
        fg="white",
        activebackground="#0077B6",
        activeforeground="white",
        relief="flat",
        cursor="hand2",
        command=search_weather
    )
    search_button.pack(pady=10, ipadx=35, ipady=10)

    result_frame = tk.Frame(
        root,
        bg="#243B53",
        padx=15,
        pady=15
    )
    result_frame.pack(padx=25, pady=20, fill="both", expand=True)

    result_label = tk.Label(
        result_frame,
        text="Enter a city name to see live weather details.",
        font=("Arial", 11),
        fg="white",
        bg="#243B53",
        justify="left",
        anchor="nw",
        wraplength=440
    )
    result_label.pack(fill="both", expand=True)

    footer = tk.Label(
        root,
        text="Powered by OpenWeather API | Python Project",
        font=("Arial", 9),
        fg="#BCCCDC",
        bg="#102A43"
    )
    footer.pack(pady=10)

    root.after(100, process_weather_result)
    if args.key and args.city:
        root.after(600, search_weather)
    root.mainloop()


if __name__ == "__main__":
    main()
