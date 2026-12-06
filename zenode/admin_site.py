from django.contrib import admin


def brand_admin():
    admin.site.site_header = "Zenode Compta"
    admin.site.site_title = "Zenode Compta"
    admin.site.index_title = "Administration"
    admin.site.site_url = "/"
