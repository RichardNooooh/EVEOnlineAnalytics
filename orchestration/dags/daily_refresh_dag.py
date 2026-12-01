from eve_market_airflow.dag_utils import (
    build_daily_market_refresh_dag,
    build_publish_market_marts_dag,
)

daily_market_refresh = build_daily_market_refresh_dag()
publish_market_marts = build_publish_market_marts_dag()
