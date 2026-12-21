from fastapi import Depends, FastAPI

from data_upload_template.app.dependencies.auth import security
from data_upload_template.app.docs import add_docs_login


def test_docs_sign_in_with_keycloak():
    issuer = "http://keycloak.invalid/realms/test"
    app = FastAPI()
    app.get("/", dependencies=[Depends(security)])(lambda: None)

    add_docs_login(app, issuer)

    schema = app.openapi()
    assert schema["paths"]["/"]["get"]["security"] == [{"Keycloak": []}]
    login = schema["components"]["securitySchemes"]["Keycloak"]
    assert login["type"] == "oauth2"
    flow = login["flows"]["authorizationCode"]
    assert flow["authorizationUrl"] == f"{issuer}/protocol/openid-connect/auth"
    assert flow["tokenUrl"] == f"{issuer}/protocol/openid-connect/token"
