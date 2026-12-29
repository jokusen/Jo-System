idf_component_register(SRCS "calcam.c" INCLUDE_DIRS "."
    REQUIRES esp_wifi esp_event esp_netif nvs_flash esp_http_server json esp_timer
    PRIV_REQUIRES esp_psram)
