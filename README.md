# Shop Contact Finder

Streamlit app that searches for businesses (hybrid: OpenStreetMap + Google Places),
visits their public websites and collects published email addresses, focused on Gmail.

## Run locally
    pip install -r requirements.txt
    streamlit run app.py

## Deploy (Streamlit Community Cloud)
1. Push this folder to a GitHub repo.
2. At share.streamlit.io choose the repo and set `app.py` as the main file.
3. In the app's Settings > Secrets add:
       GOOGLE_API_KEY = "your-key"
4. In Google Cloud: create a project, enable **Places API (New)**, enable billing, create an API key
   and restrict it to that API.

## Tips
- Start with one city and 20-50 websites to check results and cost.
- For countries, raise "Max cities" gradually; run in batches (the free tier sleeps/times out on long runs).
- Add local-language terms in "Extra search terms" (e.g. `3D-Druck Service`, `impression 3D`).
- Change the `UA` string in app.py to include your own contact URL/email.
