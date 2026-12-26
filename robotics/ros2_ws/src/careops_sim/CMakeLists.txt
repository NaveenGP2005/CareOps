cmake_minimum_required(VERSION 3.8)
project(careops_sim)

find_package(ament_cmake REQUIRED)

install(DIRECTORY maps worlds scripts
  DESTINATION share/${PROJECT_NAME}
)

ament_package()

