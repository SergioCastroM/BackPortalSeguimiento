#!/usr/bin/env bash
# Comando de inicio recomendado para Azure App Service (Python).
# timeout 120s: informes Sisben con ~20k filas no deben matar el worker.
exec gunicorn -w 2 -k uvicorn.workers.UvicornWorker --timeout 120 --bind 0.0.0.0:8000 app.main:app
