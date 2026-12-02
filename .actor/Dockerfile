# Official Apify Python 3.12 lightweight base image (zero headless browser)
FROM apify/actor-python:3.12

# Install minimal dependencies first for optimal Docker layer caching
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Copy Actor source code
COPY . ./

# Compile bytecode for faster cold-start
RUN python3 -m compileall -q src

# Launch Apify Actor entrypoint
CMD ["python3", "-m", "src"]
