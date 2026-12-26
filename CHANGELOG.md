# Changelog

## [0.2.0](https://github.com/LeonDavidZipp/data-upload-template/compare/v0.1.0...v0.2.0) (2026-12-26)


### Features

* recursive organizations & logging ([#6](https://github.com/LeonDavidZipp/data-upload-template/issues/6)) ([e678d56](https://github.com/LeonDavidZipp/data-upload-template/commit/e678d56ab14d1355f8e6ddf59893fc9d4486b7c2))

## 0.1.0 (2026-12-23)


### Features

* &lt;table name&gt;Read classes for all tables, so they can be better returned by api ([5ed9fa8](https://github.com/LeonDavidZipp/data-upload-template/commit/5ed9fa89ce4f8e3f815b3aaa32eed781853d6a9e))
* added keycloak login to swagger ui ([fe87788](https://github.com/LeonDavidZipp/data-upload-template/commit/fe877886e69702f67f10dcf8c7142d7e5774241f))
* addeed caddy for production ([485070c](https://github.com/LeonDavidZipp/data-upload-template/commit/485070cdd3a9afdb213fc4e1e32347c6e33b8734))
* additional exceptions ([23a77b6](https://github.com/LeonDavidZipp/data-upload-template/commit/23a77b6def33a84be43eafb043aa2aa0399688b9))
* app config.py with pydantic settings loading the env vars ([7a8fcae](https://github.com/LeonDavidZipp/data-upload-template/commit/7a8fcaed7eca59b4081ddfa6e62b079fd007494f))
* auth dependencies ([81eb9ec](https://github.com/LeonDavidZipp/data-upload-template/commit/81eb9ec6f3044be2af64e7e11142adaa58f7400e))
* BaseDB with migrate method and templated helper methods _update, _page, _delete, _delete_many ([367e6a7](https://github.com/LeonDavidZipp/data-upload-template/commit/367e6a7f6162d27d6fc16ae34e99f7016fa5c8b8))
* compose file ([319be4e](https://github.com/LeonDavidZipp/data-upload-template/commit/319be4ec9b31ccb4f179ff21ee88f3ded88ee306))
* cors middleware ([6b20a14](https://github.com/LeonDavidZipp/data-upload-template/commit/6b20a1436e15788c79d80d007534403c3b4c68c2))
* db models, basic interactor basic dataframely schemata ([c3be920](https://github.com/LeonDavidZipp/data-upload-template/commit/c3be920b248ebd2295c4b07f69586efee9ca7d94))
* EmailTakenError now raised if a user email is already taken ([15c04f6](https://github.com/LeonDavidZipp/data-upload-template/commit/15c04f625dce89df11ccbff819fd16881a3e60fc))
* file endpoints for listing, get and delete, adjusted FilesDB delete_many and BaseDB _delete_many for this too ([630a408](https://github.com/LeonDavidZipp/data-upload-template/commit/630a408f577273b00d94c10b076d21e61c8e1b2b))
* file scanning functions ([da642cd](https://github.com/LeonDavidZipp/data-upload-template/commit/da642cd7558d9f421782533d776ba60077ae50c5))
* file upload endpoints ([ad45da2](https://github.com/LeonDavidZipp/data-upload-template/commit/ad45da2ab8a9d34d7162370fcf19002f5273cb45))
* FilesDB to handle all file related actions ([2fb7b5a](https://github.com/LeonDavidZipp/data-upload-template/commit/2fb7b5a5f737d5d7dcc128f38092f73c39d65e72))
* FilesDB.list_organization_keys that just fetches all file keys ([d6a34f6](https://github.com/LeonDavidZipp/data-upload-template/commit/d6a34f64a4a13d29a1dc12e085bea56c9331a4f5))
* health_router & include_routers method, which registers all routers in one place ([e9cedc0](https://github.com/LeonDavidZipp/data-upload-template/commit/e9cedc0a69db185c07e59cbd6d065a825327b1e2))
* including users_router in the app ([96f738a](https://github.com/LeonDavidZipp/data-upload-template/commit/96f738a847e41cc1dc583e8cd2deaa56f2353287))
* initial app with basic dependencies, exceptions, routers ([267f29c](https://github.com/LeonDavidZipp/data-upload-template/commit/267f29c66ad6bc86c0502002b1e5e34e6b88d8e1))
* initial cleanup functionality ([7d004dc](https://github.com/LeonDavidZipp/data-upload-template/commit/7d004dccd4d48fedb95b4256feb3d33eb6791291))
* initial dockerfile ([4eb8f9a](https://github.com/LeonDavidZipp/data-upload-template/commit/4eb8f9a34b598dee463278b8b909c06153dbf077))
* initial migrations ([86abe1d](https://github.com/LeonDavidZipp/data-upload-template/commit/86abe1d91c6cd9ae391d5051a0465ab7194c9467))
* keycloak integration ([accb9cd](https://github.com/LeonDavidZipp/data-upload-template/commit/accb9cdda392608dc6c710a39d879e83060cbe0f))
* keycloak now logging the user events adn allowing mail verifications from mailpit ([93ea7e2](https://github.com/LeonDavidZipp/data-upload-template/commit/93ea7e2559bd68b62bd2765842e5fe8ea5594b8e))
* logging ([78a33ac](https://github.com/LeonDavidZipp/data-upload-template/commit/78a33ac20912954de1534f49c9a40f76bf2bd636))
* mailpit and mail verification verification ([6fb7163](https://github.com/LeonDavidZipp/data-upload-template/commit/6fb7163d4a58a52e837878c0ba53d0729f070b6a))
* members router ([81e3f16](https://github.com/LeonDavidZipp/data-upload-template/commit/81e3f163a1833c68acc1f3276c6a1c974f44380d))
* migrate function ([b8a6dfa](https://github.com/LeonDavidZipp/data-upload-template/commit/b8a6dfa5a8b0d8370d39c457804d14e8b476da3c))
* new db models User, Organization, OrganizationUser, Project ([cc70cd5](https://github.com/LeonDavidZipp/data-upload-template/commit/cc70cd5a832920e02fbf29709d59c7cf1ede0d67))
* organizations_router ([a395a37](https://github.com/LeonDavidZipp/data-upload-template/commit/a395a37f7104fb657e8f9befadcfc4fab8f5c85b))
* OrganizationUsersDB ([64ea2d8](https://github.com/LeonDavidZipp/data-upload-template/commit/64ea2d85175086eb0d5c180657bc6c825e266ac6))
* project_router ([98f0c49](https://github.com/LeonDavidZipp/data-upload-template/commit/98f0c49b193e2dfaf68c63992871701564667d88))
* ProjectsDB for project crud operations ([23d8636](https://github.com/LeonDavidZipp/data-upload-template/commit/23d8636caf0b794202f0f0e98248c2f023d87377))
* ProjectsDBDep ([d1e4840](https://github.com/LeonDavidZipp/data-upload-template/commit/d1e4840aa8c47a10c7844da8c2da421f345e4b8f))
* readiness check now depends on the db being ready ([8341907](https://github.com/LeonDavidZipp/data-upload-template/commit/8341907b44e4f506c5cd288d78c94c396c4097c0))
* rganizations and users interactors ([ab5e26f](https://github.com/LeonDavidZipp/data-upload-template/commit/ab5e26fabdc72bfe6cffc8abc1b8690f3097e6e4))
* s3 interactor ([98589d6](https://github.com/LeonDavidZipp/data-upload-template/commit/98589d69c19d0c93bd928213880d149e592021e3))
* s3 signer dependency ([e570a50](https://github.com/LeonDavidZipp/data-upload-template/commit/e570a5020ad8ca7227b63bee1a010f95d6e86f65))
* S3.copy copies file to new key without downloading it ([641ef1f](https://github.com/LeonDavidZipp/data-upload-template/commit/641ef1f3e0f02d68d40bd3bc29187427a3d19ff0))
* S3Signer for signing upload and download urls ([c3421e2](https://github.com/LeonDavidZipp/data-upload-template/commit/c3421e26816bb66fb374f85aa33f6251b68729ab))
* scan_files to scan files in parallel ([fd2b822](https://github.com/LeonDavidZipp/data-upload-template/commit/fd2b82216df86bd617db44e23952bbde2b7545c0))
* shared Limit and Offset params for endpoints ([7447d8d](https://github.com/LeonDavidZipp/data-upload-template/commit/7447d8d88e49f0059c10ec828513d4dff467e108))


### Bug Fixes

* adjusted logging configuration to prevent double logging ([5570ba2](https://github.com/LeonDavidZipp/data-upload-template/commit/5570ba205b9ae3938539fcccf92e8164b70ad7b8))
* better conversions from str to different types ([41f7a72](https://github.com/LeonDavidZipp/data-upload-template/commit/41f7a72c39fe21436da89944a124af27323ffc29))
* clean_name now also able to handle characters producing multiple other characters when transformed ([5624192](https://github.com/LeonDavidZipp/data-upload-template/commit/5624192798b9c4ad933b72874d1e6a08471d15ad))
* created_at and updated_at to only rely on server side defaults ([5c5cba4](https://github.com/LeonDavidZipp/data-upload-template/commit/5c5cba469510ea4bdabb82ddfa317df0a4206649))
* enforcing expiry needs to be set in the token as well as email requried ([bd529fd](https://github.com/LeonDavidZipp/data-upload-template/commit/bd529fda642e908025c772dda61493f1781c7a3b))
