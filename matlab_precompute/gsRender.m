function gsRender(configFile)
% Generate ground-station positions using the shared JSON configuration.
% gsRender() or gsRender("path/to/scenario_config.json")
tic
if nargin == 0
    config = loadScenarioConfig();
else
    config = loadScenarioConfig(configFile);
end
startTime = config.startTime;
stopTime = config.stopTime;
sampleTime = config.ground_station.sample_seconds;
inputFile = config.ground_station.input_file;
outputFile = config.ground_station.output_file;
outputDir = fileparts(outputFile);
if ~isfolder(outputDir)
    mkdir(outputDir);
end

if ~isfile(inputFile)
    error("gsRender:InputNotFound", "Ground-station input file not found: %s", inputFile);
end

data = readtable(inputFile, TextType="string", VariableNamingRule="preserve");
requiredColumns = ["id", "lat", "lng", "alt"];
if ~all(ismember(requiredColumns, string(data.Properties.VariableNames)))
    error("gsRender:InvalidInput", ...
        "Input CSV must contain these columns: %s", strjoin(requiredColumns, ", "));
end

gsId = data.id;
latitude = data.lat;
longitude = data.lng;
altitude = data.alt;

if ~isnumeric(gsId) || ~isnumeric(latitude) || ~isnumeric(longitude) || ~isnumeric(altitude)
    error("gsRender:InvalidInput", "id, lat, lng, and alt must be numeric.");
end

if isempty(gsId) || any(~isfinite([gsId, latitude, longitude, altitude]), "all")
    error("gsRender:InvalidInput", "Ground-station data is empty or contains non-finite values.");
end

if numel(unique(gsId)) ~= numel(gsId)
    error("gsRender:DuplicateId", "Ground-station IDs must be unique.");
end

if any(latitude < -90 | latitude > 90) || any(longitude < -180 | longitude > 180)
    error("gsRender:InvalidCoordinate", "Latitude or longitude is outside its valid range.");
end

lla = [latitude, longitude, altitude];
posEcef = lla2ecef(lla, "WGS84");

fd = fopen(outputFile, "w");
if fd == -1
    error("gsRender:FileOpenFailed", "Unable to open output file: %s", outputFile);
end
fileCleanup = onCleanup(@() fclose(fd));

fprintf(fd, "time_sec,gs_id,x_eci_m,y_eci_m,z_eci_m,x_ecef_m,y_ecef_m,z_ecef_m\n");

for t = startTime:seconds(sampleTime):stopTime
    timeSec = round(seconds(t - startTime));
    timeVector = repmat(datevec(t), height(data), 1);
    posEci = lla2eci(lla, timeVector);

    for i = 1:height(data)
        fprintf(fd, "%d,%d,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f\n", ...
            timeSec, gsId(i), ...
            posEci(i,1), posEci(i,2), posEci(i,3), ...
            posEcef(i,1), posEcef(i,2), posEcef(i,3));
    end
end

clear fileCleanup
fprintf("Wrote ground-station coordinates to %s\n", outputFile);
toc
end
