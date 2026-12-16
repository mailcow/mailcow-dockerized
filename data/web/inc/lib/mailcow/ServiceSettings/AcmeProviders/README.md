# ACME providers

Certificate authorities in the provider list of System > Configuration > Services > ACME. One JSON file per provider,
the file name is its ID (`a-z`, `0-9`, `-`). "Own ACME service" is always the last entry and needs no file.

```json
{
  "name": "Example CA",
  "directory": "https://acme.example.org/directory",
  "eab": "required",
  "test": false,
  "website": "https://example.org/acme"
}
```

- `name`: shown in the list
- `directory`: https URL of the ACME directory; the UI stores it as `DIRECTORY_URL`
- `eab`: `none`, `optional` or `required`: whether the UI asks for the key ID and HMAC key of external account binding
- `test` (optional): the CA issues test certificates that clients do not trust, the UI warns about it
- `website` (optional): https link next to the list, e.g. where to get the EAB credentials

`tests/php/ServiceSettings/AcmeProvidersTest.php` checks every file. Please add providers you have tested with mailcow.
