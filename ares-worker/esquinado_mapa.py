import rasterio

with rasterio.open('JEZ_hirise_soc_006_DTM_MOLAtopography_DeltaGeoid_1m_Eqc_latTs0_lon0_blend40.tif') as src:
    bounds = src.bounds
    print("Copiá estos valores para tu frontend:")
    print(f"Esquina Sur-Oeste: [{bounds.bottom}, {bounds.left}]")
    print(f"Esquina Nor-Este:  [{bounds.top}, {bounds.right}]")