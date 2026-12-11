from fastapi import APIRouter, HTTPException, Request

from ...services.compatibility import CompatibilityCatalog

router = APIRouter(prefix="/catalog", tags=["compatibility"])


@router.get("/packages")
def list_packages(request: Request) -> dict:
    catalog: CompatibilityCatalog = request.app.state.catalog
    return {"catalog_version": catalog.version, "packages": catalog.packages}


@router.get("/packages/{package_name}")
def lookup_package(package_name: str, request: Request, target: str = "net10.0") -> dict:
    catalog: CompatibilityCatalog = request.app.state.catalog
    result = catalog.recommend(package_name, target)
    if not result["known"]:
        raise HTTPException(status_code=404, detail="Package is not in the local catalog")
    return result
