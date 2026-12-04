# Sample price files (synthetic)

These three files are **made up**. The hospitals do not exist and the prices are
invented. They follow the CMS v2 templates so you can run the whole pipeline
end to end, and the tests use them, before you've picked a real metro area.

| File | Format |
|---|---|
| `example-general_standardcharges.json` | CMS JSON template |
| `lakeside-medical_standardcharges.csv` | CMS CSV "tall" (one row per payer) |
| `riverside-community_standardcharges.csv` | CMS CSV "wide" (one column group per payer) |
